from io import BytesIO

from PIL import Image, PngImagePlugin

from drover.desktop_screen.codec import as_jpeg, as_png


def test_driver_codec_preserves_target_geometry_and_drops_metadata() -> None:
    buffer = BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "private window title")
    with Image.new("RGBA", (1920, 1080), "blue") as source:
        source.save(buffer, "PNG", pnginfo=info)
    picture = buffer.getvalue()
    png = as_png(picture, 1024)
    jpeg = as_jpeg(picture, 1024, 80)
    assert png and jpeg
    assert png.media_type == "image/png" and jpeg.media_type == "image/jpeg"
    for result in (png, jpeg):
        assert (result.width, result.height) == (1024, 576)
        assert b"private window title" not in result.picture
        with Image.open(BytesIO(result.picture)) as frame:
            assert frame.size == (1024, 576)
            frame.verify()
    assert as_png(b"not a driver image", 1024) is None
    assert as_jpeg(picture, 1024, 0) is None
    assert as_png(picture, 99999) is None
