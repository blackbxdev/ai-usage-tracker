# Windows and macOS distribution notices

**Hold distribution until the checks below have evidence for each artifact.**
The [project license](../LICENSE) does not replace third-party terms.

## Read the notices offline

Open [INDEX.txt](../licenses/desktop/INDEX.txt) and the listed files for your platform in a text editor.
On Windows x64, look beside the executable under `_internal/licenses/desktop/`.
On either Mac architecture, choose **Show Package Contents** on the app and open `Contents/Resources/licenses/desktop/`.
The project `LICENSE` and [NOTICE](../NOTICE) sit two levels above the index.

The [spec](../tools/packaging/desktop.spec) includes the same target-specific files in smoke and normal builds without downloading texts.
[Preflight](../tools/packaging/preflight.py) checks the selected checkout files and [freeze](../tools/packaging/freeze.py) checks the exact set in the frozen notice directory.
Both use [SHA-256 pins](../tools/packaging/notices.py) after converting CRLF to LF.
When versions change, compare each file to its tagged URL in the index and review the index and hashes together.
PyInstaller's copy omits one space on each otherwise blank line 4, 26 and 27 of `COPYING.txt`.
The four PyObjC files match despite different upstream paths.

These checks verify text, not the binaries or the final installer.
Match the CPython 3.12.10 reference to the actual interpreter and check [component notices](https://github.com/python/cpython/blob/v3.12.10/Doc/license.rst) separately.
The three Qt family headers are examples, not a full copyright list.
Reconcile the Windows metapackage and Addons with the resolver report and frozen files.
Review transitive components including OpenSSL, libffi, Microsoft runtimes, graphics libraries, codecs and NSIS separately.

## What the pins establish

Use [shared requirements](../requirements-qt.txt) with the [Windows](../requirements-windows.txt) or [macOS](../requirements-macos.txt) pins.
The links below identify upstream declarations, not the files a freezer actually collects.

- **Qt for Python 6.10.2:** [PySide6-Essentials](https://pypi.org/pypi/PySide6-Essentials/6.10.2/json) and [shiboken6](https://pypi.org/pypi/shiboken6/6.10.2/json) are shared inputs.
  Windows also pins [PySide6](https://pypi.org/pypi/PySide6/6.10.2/json), which pulls in [PySide6-Addons](https://pypi.org/pypi/PySide6-Addons/6.10.2/json) at the same version.
  Each declares `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`.
- **Time zones:** [tzdata 2025.3](https://raw.githubusercontent.com/python/tzdata/2025.3/LICENSE) uses Apache 2.0.
  Include the [full license](https://raw.githubusercontent.com/python/tzdata/2025.3/licenses/LICENSE_APACHE) and check the included time zone data for separate notices.
- **Windows:** [pywin32 311 metadata](https://pypi.org/pypi/pywin32/311/json) says `PSF`, but the [build 311 Pythonwin license](https://raw.githubusercontent.com/mhammond/pywin32/b311/Pythonwin/License.txt) specifies binary redistribution conditions.
  Reproduce the applicable copyright, conditions and disclaimer and check file-specific exceptions.
- **macOS:** [pyobjc-core](https://pypi.org/pypi/pyobjc-core/11.1/json) and the [Cocoa](https://pypi.org/pypi/pyobjc-framework-Cocoa/11.1/json), [Security](https://pypi.org/pypi/pyobjc-framework-Security/11.1/json) and [UserNotifications](https://pypi.org/pypi/pyobjc-framework-UserNotifications/11.1/json) wrappers declare MIT at 11.1.
  Preserve each package's actual copyright and permission text rather than copying one wrapper's credits to all four.

## Check each deliverable

Record the tag, target, file name and SHA-256 separately for `windows-x64` (EXE), `macos-arm64` (DMG) and `macos-x64` (DMG).
Repeat for each Stable and Beta build, including any separately distributed recovery payload.

1. Compare the resolved wheels and freezer manifest with the unpacked installer, embedded archives and installed files or copied `.app`.
   Map every shipped dependency, including native libraries, plugins, codecs and data, to its version, source, license and notice path.
   Distinguish system frameworks and build-only tools from copied files, including installer stubs and helpers.
2. Record the exact CPython build and include its [license, historical terms and third-party notices](https://docs.python.org/3/license.html).
   Check bundled extensions and linked libraries separately.
   Record the PyInstaller version and compare its `COPYING.txt` with the [6.19.0 bootloader exception](../licenses/desktop/PyInstaller.txt).
   The exception covers embedding and distributing the compiled bootloader and related files in combinations, not modifications or standalone redistribution generally.
3. Check every collected Qt module and plugin against its version's license files and [Qt licensing guidance](https://doc.qt.io/qt-6/licensing.html).
   Exclude GPL-only or unverified components unless the owner establishes a compatible distribution basis.
   Do not infer eligibility from the wheel name or the application's imports.
4. For an [LGPLv3](https://www.gnu.org/licenses/lgpl-3.0.html) distribution, identify the libraries prominently and include both GPLv3 and LGPLv3 texts.
   Provide matching corresponding library source, patches and build scripts through a permitted distribution method and verify recipients can retrieve them.
   Check that terms allow library modification and reverse engineering for debugging those changes.
   Document and test loading a compatible modified library on each target, including any signing or installation constraints.
   If replacement fails, stop until an alternative under section 4 is verified, including any required relinking materials and installation information.
5. Match all three icons to [provider artwork and credits](BRANDING.md#provider-favicons-and-author-credit) and document the basis for redistributing each mark.
   If rights remain unclear, hold the package for review rather than treating attribution as permission.
6. Open `LICENSE`, `NOTICE` and all required upstream texts offline from the delivered app files after installation or copying, without the checkout or mounted image.
   Compare them with the exact inputs and save the paths, source access results and replacement test evidence with the artifact inventory.

Unknown: final runtime and bootloader versions, shipped files, complete license texts, Qt eligibility, source access, replacement behavior and artwork permissions - needs review of each native build and its distribution terms.

Last verified: 2026-12-30 at `2.3.0` (source inputs only).
