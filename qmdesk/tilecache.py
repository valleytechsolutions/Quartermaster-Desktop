"""Recent map images. The caller holds the renderer lock for caches shared between threads."""

from collections import OrderedDict


class TileCache:
    def __init__(self, count, max_bytes=0):
        self.count = count
        self.max_bytes = max_bytes
        self.images = OrderedDict()
        self.used = 0

    def clear(self):
        self.images.clear()
        self.used = 0

    def get(self, key):
        image = self.images.get(key)
        if image is not None:
            self.images.move_to_end(key)
        return image

    def keep(self, key, image):
        # Count actual pixels. A 2x tile takes four times the memory of a normal one. Leave the newest tile
        # available even if it alone exceeds the budget, or the next paint would keep requesting it.
        if self.max_bytes:
            old = self.images.pop(key, None)
            self.used += image.sizeInBytes() - (old.sizeInBytes() if old is not None else 0)
        self.images[key] = image
        while len(self.images) > self.count or (self.used > self.max_bytes and len(self.images) > 1):
            _, oldest = self.images.popitem(last=False)
            if self.max_bytes:
                self.used -= oldest.sizeInBytes()
