# Vendored Python libraries

Downloaded on 2026-12-01 from PyPI (the projects' own release channel) as wheels,
checked against the sha256 below, and copied here unmodified. Nothing is fetched
at run time. `reviewdesk/citemarks.py` puts this folder on `sys.path` to read the
mark annotations of the built PDF (a normally compressed PDF: object streams).

| library | version | source | sha256 (wheel) | licence |
| --- | --- | --- | --- | --- |
| pypdf | 5.4.0 | https://pypi.org/project/pypdf/5.4.0/ (`pypdf-5.4.0-py3-none-any.whl`) | `db994ab47cadc81057ea1591b90e5b543e2b7ef2d0e31ef41a9bfe763c119dab` | BSD-3-Clause (`pypdf/LICENSE`) |
| typing_extensions | 4.12.2 | https://pypi.org/project/typing-extensions/4.12.2/ (`typing_extensions-4.12.2-py3-none-any.whl`) | `04e5ca0351e0f3f85c6853954072df659d0d13fac324d0072316b67d7794700d` | PSF-2.0 (`typing_extensions.LICENSE`) |

Files taken: the wheel's `pypdf/` package with its licence; `typing_extensions.py`
(pypdf imports it on Python before 3.11) with its licence.

## The plans tool

`plans.py` is `plantree.py` of the plaude tools (https://github.com/Amir-Mehrpanah/plaude,
commit `396553a`), copied unmodified: standard library only. `reviewdesk/statusedit.py`
runs it as `python3 plans.py status <status> <id> --plans-dir DIR` to change a plan
node's status (it writes the roll-up of the node's ancestors). `$REVIEW_DESK_PLANS`
names another `plans` executable to use instead.
