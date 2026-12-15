import datetime as dt
import functools
import os
import shutil
import socket
import threading
import warnings
from http.server import HTTPServer, SimpleHTTPRequestHandler

import numpy as np
import pytest
from astropy.config import set_temp_cache

from chimera.controllers.imageserver.imagerequest import ImageRequest
from chimera.util.image import Image, ImageUtil


def sextractor_available():
    return any(shutil.which(program) for program in ("sextractor", "sex"))


class TestImage:
    base = os.path.dirname(__file__)

    def test_headers(self):
        img = Image.from_file(os.path.join(self.base, "teste-sem-wcs.fits"), fix=False)

        print()

        for k, v in list(img.items()):
            print(k, v, type(v))

    def test_wcs(self):
        img = Image.from_file(os.path.join(self.base, "teste-com-wcs.fits"), fix=False)
        world = img.world_at(0, 0)
        print("world value at pixel 0,0:", world)
        print(f"pixel value at world {world}:", img.pixel_at(world))
        print(
            f"world value at center pix {str(img.center())}:",
            img.world_at(img.center()),
        )
        assert world.ra.deg is not None
        assert world.dec.deg is not None

    @pytest.mark.skipif(
        not sextractor_available(), reason="SExtractor program not installed"
    )
    def test_extractor(self):
        for f in ["teste-com-wcs.fits", "teste-sem-wcs.fits"]:
            img = Image.from_file(os.path.join(self.base, f), fix=False)

            stars = img.extract()

            print()
            print(
                f"Found {len(stars)} star(s) on image {img.filename}, showing first 10:"
            )

            for star in stars[:10]:
                print(
                    star["NUMBER"],
                    star["XWIN_IMAGE"],
                    star["YWIN_IMAGE"],
                    star["FLUX_BEST"],
                )

    def test_make_filename(self):
        names = []

        for i in range(10):
            name = ImageUtil.make_filename(
                os.path.join(os.path.curdir, "autogen-$OBJECT.fits"),
                subs={"OBJECT": "M5"},
            )
            names.append(name)
            open(name, "w").close()

        for name in names:
            assert os.path.exists(name)
            os.unlink(name)

    def test_create(self):
        img = Image.create(np.zeros((100, 100)), filename="autogen-teste.fits")
        assert os.path.exists(img.filename)
        assert img.width() == 100
        assert img.height() == 100

        os.unlink(img.filename)

    def test_create_stamps_utc_date(self, tmp_path):
        before = dt.datetime.now(dt.UTC).replace(tzinfo=None)
        with warnings.catch_warnings():
            warnings.filterwarnings("error", ".*utcnow", DeprecationWarning)
            request = ImageRequest(filename=str(tmp_path / "$DATE-$TIME.fits"))
            img = Image.create(np.zeros((10, 10)), image_request=request)
        try:
            # same format as before: naive UTC, no offset suffix
            stamp = dt.datetime.strptime(img["DATE"], "%Y-%m-%dT%H:%M:%S.%f")
            assert before <= stamp <= dt.datetime.now(dt.UTC).replace(tzinfo=None)
        finally:
            img.close()


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.requests.append(self.path)
        super().do_GET()


@pytest.fixture
def image_server(tmp_path):
    """Serve tmp_path/served over HTTP, standing in for a remote imageserver."""
    served = tmp_path / "served"
    (served / "image").mkdir(parents=True)
    handler = functools.partial(_QuietHandler, directory=str(served))
    server = HTTPServer(("127.0.0.1", 0), handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield served, f"http://127.0.0.1:{server.server_port}", server.requests
    server.shutdown()
    server.server_close()


def _serve_image(served, image_id):
    img = Image.create(
        np.arange(100).reshape(10, 10), filename=str(served / "src.fits")
    )
    img.close()
    os.rename(served / "src.fits", served / "image" / image_id)
    return (served / "image" / image_id).read_bytes()


class TestImageDownload:
    def test_from_url_keeps_server_url(self, tmp_path):
        img = Image.create(np.zeros((10, 10)), filename=str(tmp_path / "local.fits"))
        img.http("http://127.0.0.1:7669/image/abc")
        url = img.url()
        img.close()

        again = Image.from_url(url)
        try:
            assert again.http() == "http://127.0.0.1:7669/image/abc"
            assert again.url() == url
        finally:
            again.close()

    def test_from_url_without_file_or_server(self, tmp_path):
        # a local-only frame that was moved away: callers expect None, not an exception
        assert Image.from_url(f"file://{tmp_path}/gone.fits,None") is None
        assert Image.from_url(f"file://{tmp_path}/gone.fits") is None

    def test_download(self, tmp_path, image_server):
        served, base, _ = image_server
        content = _serve_image(served, "abc")
        img = Image.create(np.zeros((10, 10)), filename=str(tmp_path / "local.fits"))
        img.http(f"{base}/image/abc")
        out = tmp_path / "copy.fits"
        try:
            assert ImageUtil.download(img, out_file=str(out)) is True
        finally:
            img.close()
        assert out.read_bytes() == content

    def test_download_from_remote_camera(self, tmp_path, image_server):
        # the frame exists only on the camera's machine, so from_url must go to http
        served, base, _ = image_server
        content = _serve_image(served, "abc")
        url = f"file://{tmp_path}/elsewhere/frame.fits,{base}/image/abc"
        (tmp_path / "astropy-cache").mkdir()
        with set_temp_cache(tmp_path / "astropy-cache"):
            img = Image.from_url(url)
        out = tmp_path / "frame.fits"
        try:
            assert ImageUtil.download(img, out_file=str(out)) is True
        finally:
            img.close()
        assert out.read_bytes() == content

    def test_remote_frame_is_fetched_once(self, tmp_path, image_server):
        # from_url already holds the frame: download() must not fetch it again,
        # and nothing may pile up in astropy's download cache
        served, base, requests = image_server
        content = _serve_image(served, "abc")
        cache = tmp_path / "astropy-cache"
        cache.mkdir()
        with set_temp_cache(cache):
            img = Image.from_url(
                f"file://{tmp_path}/elsewhere/frame.fits,{base}/image/abc"
            )
            out = tmp_path / "frame.fits"
            try:
                assert img["NAXIS1"] == 10
                assert ImageUtil.download(img, out_file=str(out)) is True
            finally:
                img.close()
        assert out.read_bytes() == content
        assert requests == ["/image/abc"]
        assert not [p for p in cache.rglob("*") if p.is_file()]

    def test_from_url_times_out(self, tmp_path):
        # a server that accepts the connection and never answers
        silent = socket.socket()
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        url = (
            f"file://{tmp_path}/elsewhere/frame.fits,"
            f"http://127.0.0.1:{silent.getsockname()[1]}/image/abc"
        )
        try:
            with pytest.raises(OSError):
                Image.from_url(url, timeout=0.5)
        finally:
            silent.close()

    def test_local_path_containing_http(self, tmp_path):
        # only a URL is reduced to its basename, not a local path that mentions http
        (tmp_path / "http-data").mkdir()
        path = str(tmp_path / "http-data" / "local.fits")
        img = Image.create(np.zeros((10, 10)), filename=path)
        try:
            assert img.filename == path
        finally:
            img.close()

    def test_download_without_server_url(self, tmp_path):
        img = Image.create(np.zeros((10, 10)), filename=str(tmp_path / "local.fits"))
        try:
            assert (
                ImageUtil.download(img, out_file=str(tmp_path / "copy.fits")) is False
            )
        finally:
            img.close()
        assert not (tmp_path / "copy.fits").exists()

    def test_download_times_out(self, tmp_path):
        # a server that accepts the connection and never answers
        silent = socket.socket()
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        img = Image.create(np.zeros((10, 10)), filename=str(tmp_path / "local.fits"))
        img.http(f"http://127.0.0.1:{silent.getsockname()[1]}/image/abc")
        try:
            assert (
                ImageUtil.download(
                    img,
                    out_file=str(tmp_path / "copy.fits"),
                    max_attempts=1,
                    timeout=0.5,
                )
                is False
            )
        finally:
            img.close()
            silent.close()
