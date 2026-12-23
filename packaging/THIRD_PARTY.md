# Windows runtime components

The portable download includes independently licensed software. Paths below
are relative to the extracted `runtime` folder. The exact upstream downloads
and SHA-256 digests are recorded in `packaging/windows.lock.json` in the
source repository.

## Qt and Qt for Python

This application uses Qt, PySide6 Essentials and Shiboken6 6.12.1, copyright
The Qt Company Ltd. and contributors, under the GNU Lesser General Public
License version 3. The libraries are dynamically loaded. Copies of the LGPL
and GPL are in `notices/qtbase/LGPL-3.0-only.txt` and
`notices/qtbase/GPL-3.0-only.txt`. Additional upstream notices and dependency
attributions are in `notices/qtbase`, `notices/qtsvg` and `notices/pyside`.
Attributions cover the upstream source distributions, including optional
components that may be absent from the portable package.

The unmodified corresponding sources can be downloaded at no charge:

- [Qt Base 6.12.1](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.zip)
- [Qt SVG 6.12.1](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtsvg-everywhere-src-6.12.1.zip)
- [PySide and Shiboken 6.12.1](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.zip)

You may modify and replace the LGPL libraries and reverse engineer the
application for debugging changes to them. Close the application, back up
`Lib/site-packages/PySide6` and `Lib/site-packages/shiboken6`, replace them
with compatible builds for the same Python ABI and Windows architecture,
then restart. The application performs no runtime signature check on those
libraries.

## Python and signal processing

| Component | License files |
| --- | --- |
| CPython 3.14.11 and embedded dependencies | `LICENSE.txt` |
| NumPy 2.5.5 | `Lib/site-packages/numpy-2.5.5.dist-info/licenses/` |
| SciPy 1.18.1 | `Lib/site-packages/scipy-1.18.1.dist-info/LICENSE.txt` |
| PyYAML 6.0.4 | `Lib/site-packages/pyyaml-6.0.4.dist-info/licenses/` |
| PyQtGraph 0.14.0 | `Lib/site-packages/pyqtgraph-0.14.0.dist-info/licenses/` and `Lib/site-packages/pyqtgraph/colors/maps/` |
| Colorama 0.4.6 | `Lib/site-packages/colorama-0.4.6.dist-info/licenses/` |
| pylsl 1.19.1 | `notices/pylsl-LICENSE.txt` |
| liblsl shipped with pylsl 1.19.1 | `notices/liblsl-LICENSE.txt` |

Microsoft Visual C++ runtime DLLs supplied with CPython and the Qt wheels
are copyright Microsoft Corporation. They are included for use with the
application. The Boost Software License referenced in the liblsl notice is
also included at `notices/qtbase/BSL-1.0.txt`.
