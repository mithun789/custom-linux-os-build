#!/usr/bin/env bash
# Make po/orchard.pot again from the source, and bring every LANG.po up to date with it.
# Needs gettext (xgettext, msgmerge). Run from anywhere: orchard-os/po/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."
SOURCES=(overlay/usr/bin/orchard-welcome overlay/usr/lib/orchard/orchard_control.py)
xgettext --language=Python --keyword=_ --keyword=N_ --from-code=UTF-8 --package-name="Orchard OS" \
    --msgid-bugs-address="https://github.com/mithun789/custom-linux-os-build/issues" \
    --add-comments=Translators --sort-by-file --omit-header -o po/orchard.pot.body "${SOURCES[@]}"
{
    printf '%s\n' "# Orchard OS: translations of Orchard's own windows (Welcome, Control Centre)." \
        "# Made by po/update.sh from the source; do not edit by hand." "#" 'msgid ""' 'msgstr ""' \
        '"Project-Id-Version: Orchard OS\n"' \
        '"Report-Msgid-Bugs-To: https://github.com/mithun789/custom-linux-os-build/issues\n"' \
        '"MIME-Version: 1.0\n"' '"Content-Type: text/plain; charset=UTF-8\n"' '"Content-Transfer-Encoding: 8bit\n"' ""
    cat po/orchard.pot.body
} > po/orchard.pot
rm po/orchard.pot.body
for f in po/*.po; do
    msgmerge --quiet --update --backup=none --no-fuzzy-matching "$f" po/orchard.pot
done
python3 packaging/po.py check po/orchard.pot po/si.po >/dev/null
echo "po/orchard.pot and $(ls po/*.po | wc -l) translations are up to date."
