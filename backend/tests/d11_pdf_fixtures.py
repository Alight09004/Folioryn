"""Generated, test-owned PDF fixtures. No private or copyrighted documents."""

import io
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def font_path() -> str:
    for name in ("C:/Windows/Fonts/arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(name).is_file():
            return name
    raise RuntimeError("D1.1 synthetic fixtures require Arial or DejaVu Sans")


def scanned_page(lines: list[str], *, size=(1200, 1600), font_size=38,
                 jpeg_quality=88) -> bytes:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_path(), font_size)
    top = 75
    for line in lines:
        draw.text((70, top), line, fill="black", font=font)
        top += font_size * 2
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=jpeg_quality)
    image.close()
    return output.getvalue()


def image_pdf(pages: list[bytes], *, native_prefix: str | None = None,
              image_box=(0, 0, 600, 800)) -> bytes:
    """One JPEG per page; optional real PDF text on the first page."""
    count = len(pages)
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [" + b" ".join(
                   f"{3 + i * 3} 0 R".encode() for i in range(count)) +
                   b"] /Count " + str(count).encode() + b" >>"]
    for index, pixels in enumerate(pages):
        page_no = 3 + index * 3
        image_no, content_no = page_no + 1, page_no + 2
        x, y, width, height = image_box
        commands = f"q {width} 0 0 {height} {x} {y} cm /Im0 Do Q\n".encode()
        if index == 0 and native_prefix:
            safe = native_prefix.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands += f"BT /F1 18 Tf 50 740 Td ({safe}) Tj ET\n".encode("ascii")
        resources = f"/XObject << /Im0 {image_no} 0 R >>".encode()
        if native_prefix:
            resources += b" /Font << /F1 " + str(3 + count * 3).encode() + b" 0 R >>"
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << " +
                       resources + b" >> /Contents " + str(content_no).encode() + b" 0 R >>")
        objects.append(b"<< /Type /XObject /Subtype /Image /Width 1200 /Height 1600 "
                       b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length " +
                       str(len(pixels)).encode() + b" >>\nstream\n" + pixels + b"\nendstream")
        objects.append(b"<< /Length " + str(len(commands)).encode() + b" >>\nstream\n" +
                       commands + b"endstream")
    if native_prefix:
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    start = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(output)
