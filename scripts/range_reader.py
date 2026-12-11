import io

BLOCK_BYTES = 512 * 1024
LIMIT_BYTES = 40 * 1024 * 1024


class RangeReader(io.RawIOBase):
    """Seek in a public HTTP resource without fetching the full file."""

    def __init__(self, session, url):
        self.session = session
        self.url = url
        self.position = 0
        self.blocks = {}
        with session.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=20) as response:
            content_range = response.headers.get("Content-Range", "")
            if response.status_code != 206 or not content_range.startswith("bytes 0-0/"):
                raise OSError("Зеркало не подтвердило HTTP Range")
            self.size = int(content_range.split("/")[1])

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        position = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}[whence] + offset
        if position < 0:
            raise OSError("Отрицательная позиция чтения")
        self.position = position
        return position

    def read(self, size=-1):
        end = self.size if size < 0 else min(self.position + size, self.size)
        if end - self.position > LIMIT_BYTES:
            raise OSError("Запрошен диапазон больше 40 МиБ")
        output = bytearray()
        while self.position < end:
            first = self.position // BLOCK_BYTES * BLOCK_BYTES
            last = min(first + BLOCK_BYTES, self.size) - 1
            if first not in self.blocks:
                self.blocks[first] = self.download(first, last)
            count = min(last + 1, end) - self.position
            index = self.position - first
            output.extend(self.blocks[first][index:index + count])
            self.position += count
        return bytes(output)

    def download(self, first, last):
        if (len(self.blocks) + 1) * BLOCK_BYTES > LIMIT_BYTES:
            raise OSError("Достигнут предел чтения 40 МиБ")
        headers = {"Range": f"bytes={first}-{last}", "Accept-Encoding": "identity"}
        with self.session.get(self.url, headers=headers, stream=True, timeout=20) as response:
            if response.status_code != 206 or not response.headers.get("Content-Range", "").startswith(
                    f"bytes {first}-{last}/"):
                raise OSError("Зеркало вернуло неверный диапазон")
            data = response.content
            if len(data) != last + 1 - first:
                raise OSError("Получена некорректная длина диапазона")
            return data
