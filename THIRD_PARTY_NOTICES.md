# Third-party notices

The MIT license in [LICENSE](LICENSE) covers the source code written for this project.
The components below are distributed with it under their own licenses.

## Wireproxy

- File: `vendor/wireproxy.exe` (also downloaded by `scripts/build-app.ps1`)
- Version: v1.1.3
- Source: https://github.com/windtf/wireproxy
- License: ISC

```text
Copyright (c) 2026 Tsz Fung Wong <im@windtfw.com>

Permission to use, copy, modify, and distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
```

## Libraries bundled into the installer

`Arsip-Setup.exe` also bundles the Python packages listed in `backend/requirements.txt`
and the npm packages listed in `package.json`. Each keeps its own license; see the
package's own metadata.
