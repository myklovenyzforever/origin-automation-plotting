Read [SKILL.md](SKILL.md) first. Use [references/journal.md](references/journal.md) for quantitative journal figures. The local template is `templates/2.6.opju`. Use explicit blank mode for a clean public installation.

Run here with `PYTHONDONTWRITEBYTECODE=1`.

- `python -B -X utf8 runtime/origin_linter.py runtime examples`
- `python -B -X utf8 -m unittest discover -s tests`
- For the local report bundle only, when `runtime/origin_adjust.py` exists, run `python -B -X utf8 runtime/origin_adjust.py --check`. Keep the report's outside-top legend checks separate from the journal layout.

Keep templates, data, original projects and generated outputs local. Review the Git allowlist and staged files before publishing. Do not force-add excluded files. Preserve the original style kit and linter for projects that verify their hashes.

Equipment icons in PFDs must use 0-degree flat orthographic front elevation without isometric/3/4 perspective.
