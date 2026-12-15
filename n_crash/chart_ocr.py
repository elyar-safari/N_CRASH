"""Read a small in-memory PNG crop with the local Windows OCR engine."""

import asyncio
import base64
from struct import unpack

from .chart_digits import recognize_digits
from .chart_rounds import multiplier_from_text


class ChartReader:
    def __init__(self):
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.globalization import Language

        self.engine = (OcrEngine.try_create_from_user_profile_languages()
                       or OcrEngine.try_create_from_language(Language("en-US")))
        if self.engine is None:
            raise RuntimeError("Windows has no OCR language available")
        self.runner = asyncio.Runner()

    def close(self):
        self.runner.close()

    def read(self, encoded):
        png = base64.b64decode(encoded, validate=True)
        if len(png) < 24 or not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
            raise ValueError("Expected a PNG chart crop")
        width, height = unpack(">II", png[16:24])
        if not (1 <= width <= 1000 and 1 <= height <= 360):
            raise ValueError("Chart crop dimensions are invalid")
        digits = recognize_digits(png)
        winrt = self.runner.run(self.recognize(png))
        if digits is None:
            return winrt
        return digits if winrt in (None, digits) else None

    async def recognize(self, png):
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        with InMemoryRandomAccessStream() as stream:
            with DataWriter(stream.get_output_stream_at(0)) as writer:
                writer.write_bytes(png)
                await writer.store_async()
            stream.seek(0)
            decoder = await BitmapDecoder.create_async(stream)
            with await decoder.get_software_bitmap_async() as bitmap:
                result = await self.engine.recognize_async(bitmap)
        return multiplier_from_text(result.text)
