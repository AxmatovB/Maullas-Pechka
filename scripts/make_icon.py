"""Генерирует web/favicon.ico в стиле фона (дизеринг по матрице Байера).

Запуск из корня проекта:  python scripts/make_icon.py
Использует только стандартную библиотеку.
"""
import struct
import zlib
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "web" / "favicon.ico"
BAYER = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]
COLORS = (10, 12, 18), (94, 40, 22), (255, 154, 92)    # фон, тусклый, яркий
SIZES = [16, 32, 48, 64, 128, 256]


def png(size):
    """Нарисовать значок заданного размера и вернуть его как PNG."""
    grid = 16 if size <= 32 else 32          # число точек узора по стороне
    rows = b""
    for y in range(size):
        row = bytearray([0])                 # 0 = строка PNG без фильтра
        for x in range(size):
            px, py = (x + .5) / size, (y + .5) / size
            r = 0.2                          # радиус скругления углов
            dx, dy = max(r - px, 0, px - (1 - r)), max(r - py, 0, py - (1 - r))
            if dx * dx + dy * dy > r * r:
                row += bytes(4)              # прозрачный угол
                continue
            gx, gy = x * grid // size, y * grid // size
            cx, cy = (gx + .5) / grid, (gy + .5) / grid
            v = max(0, 1 - ((cx - .5) ** 2 + (cy - .58) ** 2) ** .5 / .46)   # «уголёк»
            level = min(2, int(v * 2.6 + BAYER[gy % 4][gx % 4] / 16))
            row += bytes(COLORS[level]) + b"\xff"
        rows += bytes(row)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def main():
    """Собрать ICO из PNG всех размеров."""
    images = [png(s) for s in SIZES]
    offset = 6 + 16 * len(SIZES)
    header = struct.pack("<HHH", 0, 1, len(SIZES))
    for size, data in zip(SIZES, images):
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    OUTPUT.write_bytes(header + b"".join(images))
    print("Готово:", OUTPUT)


if __name__ == "__main__":
    main()
