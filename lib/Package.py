import struct
import zlib

from _io import BufferedReader
from pathlib import Path
from typing import NamedTuple, Self

HEADER_FORMAT = struct.Struct("<4sII24xIII16xI28x")

DBPF_MAGIC_NUMBER = b"DBPF"
MAJOR_VERSION = 2
MINOR_VERSION = 1

RESOURCE_TYPES = {
    0x03B33DDF: "XML"
}

class PackageHeader(NamedTuple):
    magic: bytes
    major: int
    minor: int
    index_cnt: int
    index_pos_fallback: int
    index_size: int
    index_position: int

class PackageIndexEntry(NamedTuple):
    rtype: int
    rgroup: int
    rinstance: int
    offset: int
    file_size: int
    mem_size: int
    compression: int

class PackageError(Exception):
    pass

class Package:

    def __init__(self, fname: str, fstream: BufferedReader, header: PackageHeader) -> None:
        self.fname: str = fname
        self._stream: BufferedReader = fstream
        self.header: PackageHeader = header

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._stream.close()

    @classmethod
    def open(cls, path) -> Self:
        # Open an existing .package file.
        fstream: BufferedReader  = open(path, 'rb')
        try:
            # Read header and verify we are looking at the correct file type.
            header: bytes = fstream.read(96)
            if len(header) != 96:
                raise PackageError(f"Incorrect file header size. Sought 96, got {len(header)}.")    
            
            unpacked: PackageHeader = PackageHeader._make(HEADER_FORMAT.unpack(header))
            if unpacked.magic != DBPF_MAGIC_NUMBER:
                raise PackageError("Incorrect magic number! Are you sure this is a DBPF file?")
            elif unpacked.major != MAJOR_VERSION or unpacked.minor != MINOR_VERSION:
                raise PackageError("Incorrect DBPF versions. Are you sure this file is for The Sims 4?")        
        
        except PackageError as e:
            fstream.close()
            raise e
        
        fname: str = Path(path).name
        return cls(fname, fstream, unpacked)

    def read_index(self) -> list[PackageIndexEntry]:
        # List package contents.
        if (index_cnt := self.header.index_cnt) == 0:
            return []

        # Index position is where the index starts. Unless it's 0. In that case we use the fallback position.
        index_pos: int = (
            self.header.index_position
            or self.header.index_pos_fallback
        )
        if index_pos == 0:
            raise PackageError("Package has contents, but no valid index position.")

        self._stream.seek(index_pos)
        index_type: int = self._read_u32()

        '''
        Determine if type/group/inst sharing was used when building this package.
        This is a space-saving technique, where these values are stored package-wide instead of per resource.
        Eg. A package containing ONLY XML tuning files will only need to specify that type = 0x03B33DDF at the top,
        rather than repeating that per-resource.
        '''
        shared_type = self._read_u32() if index_type & 0x01 else None
        shared_group = self._read_u32() if index_type & 0x02 else None
        shared_inst_hi = self._read_u32() if index_type & 0x04 else None

        index_entries: list[PackageIndexEntry] = []

        # Read every entry in the index.
        for _ in range(index_cnt):
            # Read type, group, and instance info if not shared.
            res_type = (
                shared_type if shared_type is not None else self._read_u32()
            )
            group = (
                shared_group if shared_group is not None else self._read_u32()
            )
            inst_hi = (
                shared_inst_hi if shared_inst_hi is not None else self._read_u32()
            )
            # Instance ID is 64 bits long, so the second half still needs to be read.
            inst_lo = self._read_u32()
            instance = (inst_hi << 32) | inst_lo
            
            offset = self._read_u32()
            # Masking 0x7FFFFFFF lops off the top bit. s4pi ignores this bit while reading, too.
            # Not entirely sure of the bit's significance.
            file_size = self._read_u32() & 0x7FFFFFFF
            mem_size = self._read_u32()

            # Compression is stored using 2 bytes, and the others are seemingly junk.
            # Mask to isolate the 2 bytes we care about.
            compression = self._read_u32() & 0xFFFF

            entry = PackageIndexEntry(
                res_type,
                group,
                instance,
                offset,
                file_size,
                mem_size,
                compression
            )
            index_entries.append(entry)

        return index_entries

    def print_index(self) -> None:
        # Pretty prints the package index to stdout.
        index: list[PackageIndexEntry] = self.read_index()
        print(f"Package Index - {self.fname} ({len(index)} resources)")
        row = "{:<12} {:<10} {:<18} {:>10} {:>12} {:>12} {:>11}"
        header = row.format(
            "Type", "Group", "Instance", "Offset", "File Size", "Mem Size", "Compression"
        )
        print(header)
        print("-" * len(header))

        for entry in index:
            print(row.format(
                # Fall back to the raw type ID if we don't have a name for it.
                RESOURCE_TYPES.get(entry.rtype, f"0x{entry.rtype:08X}"),
                f"0x{entry.rgroup:08X}",
                f"0x{entry.rinstance:016X}",
                f"0x{entry.offset:X}",
                f"{entry.file_size:,}",
                f"{entry.mem_size:,}",
                f"0x{entry.compression:04X}"
            ))

    def get_resource(self, entry: PackageIndexEntry) -> bytes:
        # Finds one index entry, and returns its uncompressed bytes.
        self._stream.seek(entry.offset)
        if entry.file_size == entry.mem_size:
            data: bytes = self._stream.read(entry.file_size)
        else:
            data: bytes = self.decompress(entry.file_size, entry.mem_size)
        return data

    def decompress(self, fsize: int, msize: int) -> bytes:
        # Decompress fsize data from _stream's current index, to msize.
        raw_data: bytes = self._stream.read(fsize)

        if len(raw_data) != fsize:
            raise PackageError(f"File truncated! Got {len(raw_data)} bytes, expected {fsize}.")

        # Find which compression type was used using first 2 bytes.
        if raw_data[0] == 0x78:
            # Compression type is zlib.
            decomp: bytes = zlib.decompress(raw_data)
            if len(decomp) == msize:
                return decomp
            else:
                raise PackageError("Post-decompression data is not of expected length.")
        elif raw_data[1] == 0xFB:
            # Compression type is refpack.
            raise NotImplementedError("No implementation/support for RefPack compression type.")
        else:
            raise PackageError(f"Unrecognized compression type: {raw_data[:2].hex(" ")}")

        return

    def refpack_d(self, data):
        # Decompresses resource data using EA's RefPack compression algorithm.
        return

    # ----- HELPER FUNCTIONS -----

    def _read_u32(self) -> int: # Read next u32 int from stream.
        data = self._stream.read(4)
        if len(data) != 4:
            raise PackageError("Unexpected EOF.")
        return int.from_bytes(data, "little")

def main(): # initial testing with a pretty simple mod
    with Package.open("samples/tyjokr_LessFrequentIdles.package") as p:
        index = p.read_index()
        for e in index:
            p.get_resource(e)

    exit(0)

if __name__ == "__main__":
    main()