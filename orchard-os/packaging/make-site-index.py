#!/usr/bin/env python3
"""Write the landing pages of the Orchard apt repository site.

Usage: make-site-index.py SITEDIR VERSION KEY_FINGERPRINT
"""
import html
import sys
from pathlib import Path

URL = "https://mithun789.github.io/custom-linux-os-build/apt"


def page(title, body):
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body {{ font: 16px/1.5 Inter, system-ui, sans-serif; max-width: 760px; margin: 40px auto; padding: 0 20px; color: #1d2433; }}
code, pre {{ font-family: "JetBrains Mono", ui-monospace, monospace; background: #f2f4f8; border-radius: 6px; }}
pre {{ padding: 12px 14px; overflow-x: auto; }}
code {{ padding: 1px 5px; }}
h1 {{ font-size: 28px; }}
small {{ color: #5b6475; }}
</style></head><body>
{body}
</body></html>
"""


def main():
    site, version, fpr = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    pretty = " ".join(fpr[i:i + 4] for i in range(0, len(fpr), 4))
    apt = page("Orchard OS packages", f"""
<h1>Orchard OS packages</h1>
<p>Orchard's own tools (Orchard Agent, Autopilot, Doctor, the desktop and its themes) for Ubuntu 24.04,
amd64 and arm64. Version <b>{html.escape(version)}</b>.</p>
<h2>Orchard OS installed from an ISO</h2>
<p>New Orchard OS ISOs already use this repository. On an Orchard OS 1.2 system, turn it on and switch
the tools over to packages once:</p>
<pre>curl -fsSLO {URL}/orchard-repo
sudo bash orchard-repo adopt</pre>
<h2>Any Ubuntu 24.04 computer</h2>
<pre>curl -fsSLO {URL}/orchard-repo
sudo bash orchard-repo enable
sudo apt install orchard-ai orchard-system   # or orchard-os for the whole desktop</pre>
<h2>NVIDIA Jetson Orin Nano (JetPack 7.2)</h2>
<pre>curl -fsSLO {URL}/orchard-jetson-setup
sudo bash orchard-jetson-setup install</pre>
<p><small>Signing key fingerprint: <code>{html.escape(pretty)}</code>
(<a href="orchard-archive-keyring.asc">orchard-archive-keyring.asc</a>).
Source: <a href="https://github.com/mithun789/custom-linux-os-build">github.com/mithun789/custom-linux-os-build</a></small></p>
""")
    (site / "apt").mkdir(parents=True, exist_ok=True)
    (site / "apt" / "index.html").write_text(apt)
    (site / "index.html").write_text(page("Orchard OS", f"""
<h1>Orchard OS</h1>
<p>An Ubuntu 24.04 based desktop with built-in local AI.</p>
<ul>
<li><a href="https://github.com/mithun789/custom-linux-os-build/releases/latest">Download the ISO</a></li>
<li><a href="apt/">Orchard package repository</a></li>
</ul>
"""))
    (site / ".nojekyll").write_text("")


if __name__ == "__main__":
    main()
