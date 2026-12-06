#!/usr/bin/env python3
"""Копия встроенной обложки Estuary в пользовательские аддоны Kodi с другим порядком
пунктов главного меню: «Видео» выше «Дополнений».

Встроенная обложка лежит во Flatpak (только чтение); копия в ~/.var/app/tv.kodi.Kodi/
data/addons имеет приоритет. Копия пересоздаётся при каждом запуске install.sh из
текущей версии Kodi, поэтому после обновления Kodi достаточно повторить установку.

  patch_estuary.py <исходный skin.estuary> <каталог назначения>
"""
import re
import shutil
import sys
from pathlib import Path

ITEM_RE = re.compile(r"[ \t]*<item>(?:(?!</item>).)*?</item>\n", re.S)


def reorder(xml: str) -> str:
    items = list(ITEM_RE.finditer(xml))

    def find(item_id: str):
        for m in items:
            if f'<property name="id">{item_id}</property>' in m.group(0):
                return m
        raise SystemExit(f"пункт меню {item_id} не найден в Home.xml")
    addons, video = find("addons"), find("video")
    if video.start() < addons.start():
        return xml  # уже переставлено
    block = video.group(0)
    xml = xml[:video.start()] + xml[video.end():]
    return xml[:addons.start()] + block + xml[addons.start():]


def main() -> int:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    if not (src / "xml" / "Home.xml").is_file():
        raise SystemExit(f"нет {src}/xml/Home.xml")
    tmp = dst.with_name(dst.name + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp)
    home = tmp / "xml" / "Home.xml"
    home.write_text(reorder(home.read_text("utf-8")), "utf-8")
    shutil.rmtree(dst, ignore_errors=True)
    tmp.rename(dst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
