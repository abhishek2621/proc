from io import BytesIO

from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError


def clean_photo(upload):
    if not upload or not 0 < upload.size <= 512 * 1024:
        raise ValidationError("Capture a JPEG of up to 512 KB and retry.")
    try:
        with Image.open(upload, formats=["JPEG"]) as image:
            if not (160 <= image.width <= 1280 and 120 <= image.height <= 1280):
                raise ValidationError("Camera image dimensions are outside the supported range.")
            image.load()
            clean = BytesIO()
            image.convert("RGB").save(clean, format="JPEG", quality=80)
            return clean.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError) as exc:
        raise ValidationError("Invalid JPEG. Capture a new photo and retry.") from exc
