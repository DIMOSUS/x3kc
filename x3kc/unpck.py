"""Unpack X3 .pck files into plain files. A .pck is read as the game reads it (x3_src src/archive/resource.cpp
decodeResource): a gzip stream, a gzip stream XOR-masked with the first byte ^ 0xC8, or else plain content as it is.

    x3kc unpck <src dir> <dst dir> [ext]      .pck -> .xml (ext), other files copied as they are
"""
import gzip
import os
import shutil
import sys

GZIP_MAGIC = b'\x1f\x8b'
MASK_BASE = 0xC8  # a masked file's first byte is MASK_BASE ^ its key


def unpack(b):
    if b[:2] == GZIP_MAGIC:
        return gzip.decompress(b)
    if len(b) >= 3:
        k = b[0] ^ MASK_BASE
        if bytes((b[1] ^ k, b[2] ^ k)) == GZIP_MAGIC:
            return gzip.decompress(bytes(x ^ k for x in b[1:]))
    return bytes(b)  # neither: the game takes the bytes as they are


def main():
    src, dst = sys.argv[1], sys.argv[2]
    ext = sys.argv[3] if len(sys.argv) > 3 else '.xml'
    os.makedirs(dst, exist_ok=True)
    n = bad = 0
    for f in sorted(os.listdir(src)):
        p = os.path.join(src, f)
        if not os.path.isfile(p):
            continue
        if f.lower().endswith('.pck'):
            try:
                data = unpack(open(p, 'rb').read())         # before opening: a failure keeps the old file
                open(os.path.join(dst, f[:-4] + ext), 'wb').write(data)
                n += 1
            except Exception as x:
                bad += 1
                print('failed', f, x)
        else:
            shutil.copyfile(p, os.path.join(dst, f))
            n += 1
    print(n, 'files,', bad, 'failed')


if __name__ == '__main__':
    main()
