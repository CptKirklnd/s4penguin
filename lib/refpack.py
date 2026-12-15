# Implementations of EA's RefPack compression format.
class CompressionError(Exception):
    pass

def decompress(data: bytes, filesize: int, memsize: int) -> bytes:
    '''
    Decompresses data written using RefPack compression.
    Format: [marker][size][command][command][command]...[end command]
    '''
    def _copy_plaintext(pos: int, n: int) -> int:
        # Copy n bytes from data, starting at pos, onto the end of output.
        # Returns the position in data just after the copied bytes.
        if pos + n > len(data):
            raise CompressionError(f"Ran out of input: needed {n} literal bytes at position {pos}.")
        output.extend(data[pos:pos + n])
        return pos + n

    def _copy_back(n: int, offset: int) -> None:
        # Copies n bytes from a previous part of the output.
        start = len(output) - offset
        if start < 0:
            raise CompressionError("Output data too short to copy earlier bytes from.")
        for i in range(n):
            output.append(output[start + i])
    
    if data[1] != 0xFB: # Confirm that we are looking at RefPack compressed data.
        raise CompressionError("Compressed data did not include RefPack compression format marker.")
    
    # Read length of uncompressed data from data.
    size_width: int = 4 if data[0] == 0x80 else 3 # How many bytes is the size stored in?
    pos = 2 + size_width
    size: int = int.from_bytes(data[2:pos], "big")

    if size != memsize:
        raise CompressionError("Decompressed data will not match expected size.")

    output = bytearray()
    while len(output) < size:
        command: bytes = data[pos:pos+1]
        
        # byte 0 stores command type and how many bytes to read
        b0: bytes = command[0]
        
        if b0 <= 0x7F:
            b1 = data[pos+1]
            n_plaintext = b0 & 0x03
            n_copy = ((b0 & 0x1C) >> 2) + 3
            copy_offset = ((b0 & 0x60) << 3) + b1 + 1

            pos = _copy_plaintext(pos+2, n_plaintext)
            _copy_back(n_copy, copy_offset)
        elif b0 <= 0xBF:
            b1 = data[pos+1]
            b2 = data[pos+2]
            n_plaintext = b1 >> 6
            n_copy = (b0 & 0x3F) + 4
            copy_offset = ((b1 & 0x3F) << 8) + b2 + 1

            pos = _copy_plaintext(pos + 3, n_plaintext)
            _copy_back(n_copy, copy_offset)
        elif b0 <= 0xDF:
            b1 = data[pos+1]
            b2 = data[pos+2]
            b3 = data[pos+3]
            n_plaintext = b0 & 0x03
            n_copy = ((b0 & 0x0C) << 6) + b3 + 5
            copy_offset = ((b0 & 0x10) << 12) + (b1 << 8) + b2 + 1

            pos = _copy_plaintext(pos + 4, n_plaintext)
            _copy_back(n_copy, copy_offset)
        elif b0 <= 0xFB:
            n = ((b0 & 0x1F) << 2) + 4 #bottom 5 bits * 4 + 4
            pos = _copy_plaintext(pos + 1, n)
        elif b0 <= 0xFF:
            pass
        else:
            raise CompressionError("Encountered unknown command type while parsing input.")

    return bytes(output)

if __name__ == "__main__":
    from pathlib import Path

    # TODO: This is quick and dirty claudeslop bc I didn't want to set up test infra yet.

    # Swap in any sample name from tests/test_resources/refpack/.
    sample = "banana"
    sample_dir = Path(__file__).parent.parent / "tests" / "test_resources" / "refpack"

    data = (sample_dir / f"{sample}.refpack").read_bytes()
    expected = (sample_dir / f"{sample}.expected").read_bytes()

    result = decompress(data, len(data), len(expected))
    print("MATCH" if result == expected else "MISMATCH")
    print(f"Expected: {expected!r}")
    print(f"Got:      {result!r}")

    exit(0)