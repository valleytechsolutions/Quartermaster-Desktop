# Windows QtWebEngine notices

The Windows package uses **PySide6 / Qt 6.8.3** and includes QtWebEngine for the
optional MapLibre renderer. The build pins the matching Addons, Essentials and
shiboken versions and retains the Qt libraries as separate files under `_internal`.
The application's own GPL-3.0 license is included beside its engine license.
MapLibre's notice is in `_internal/qmdesk/assets/maplibre/LICENSE.txt`.

`QtWebEngine-6.8.3-notices.zip` contains unmodified license, copyright, copying,
notice, unlicense and `README.chromium` files from the official QtWebEngine
6.8.3 source archive. Existing nonstandard files referenced by `License File`
entries are included too. Paths in the ZIP match the upstream archive after
removing its enclosing directory. `SOURCE-MANIFEST.json` identifies the source,
selection scope and SHA-256 for every included file. Extract this ZIP to read
the notices; its contents are data, not an installer.

This is a broad source notice collection. It includes optional components and
build/test dependencies, so it is not a claim that every listed component is
linked into the application. References to dependencies absent from the official
source archive remain in their original `README.chromium` context.

Source archive:
[qtwebengine-everywhere-src-6.8.3.tar.xz](https://download.qt.io/archive/qt/6.8/6.8.3/submodules/qtwebengine-everywhere-src-6.8.3.tar.xz)

Verified SHA-256:
`df4e19ba2b3a540551b6f998d62597377ffa688c1cff564589b7da2e2bf87337`

Qt source modules for the matching release are available from the
[Qt 6.8.3 source archive](https://download.qt.io/archive/qt/6.8/6.8.3/submodules/).
Qt for Python source and licensing information are available from
[PySide 6.8.3](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.8.3).
Keep upstream attribution and license texts when redistributing or changing
these libraries. Qt's [WebEngine licensing guide](https://doc.qt.io/qt-6.8/qtwebengine-licensing.html)
explains its Qt and Chromium components; that living guide may describe a later
6.8 patch release than this pinned notice archive.

Changing the supported packaging Qt version requires reviewing and updating
this notice collection together with `requirements-windows-build.txt` and the
version assertion in `tools/build-windows.ps1`.
