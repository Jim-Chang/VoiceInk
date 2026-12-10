#!/usr/bin/env python3
"""印出一個檔案有多少比例在記憶體(檔案快取)裡:mmap + mincore,不讀內容。

用法: python3 -I scripts/bench/file_resident.py 模型.gguf
每 3 秒記一次: while true; do echo "$(date +%s) $(python3 -I scripts/bench/file_resident.py 模型.gguf)"; sleep 3; done
"""
import ctypes
import mmap
import os
import sys

libc = ctypes.CDLL(None, use_errno=True)
fd = os.open(sys.argv[1], os.O_RDONLY)
size = os.fstat(fd).st_size
mm = mmap.mmap(fd, size, access=mmap.ACCESS_COPY)  # 私有對應:不會改到檔案,也不會讀進來
pages = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
vec = (ctypes.c_ubyte * pages)()
base = ctypes.c_void_p(ctypes.addressof(ctypes.c_char.from_buffer(mm)))
if libc.mincore(base, ctypes.c_size_t(size), vec) != 0:
    raise OSError(ctypes.get_errno(), "mincore")
res = sum(1 for b in vec if b & 1)
print(f"{res / pages * 100:.1f}% resident ({res * mmap.PAGESIZE / 2**30:.2f} of {size / 2**30:.2f} GB)")
