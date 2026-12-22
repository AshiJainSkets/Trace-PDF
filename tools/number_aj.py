# AJ378: Maintenance tool. It gives every "AJ#:" / "AJn:" comment in the project a unique, sequential number (in file order) and
# AJ379: regenerates the AJ index inside docs/CODE_GUIDE.md. Run it after adding or removing comments:  python tools\number_aj.py
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTS = {".py", ".js", ".css", ".html"}  # AJ380: only source files carry AJ comments; docs and generated data are skipped.
SKIP = {"storage", "__pycache__", ".pytest_cache", "vendor", "node_modules"}
PAT = re.compile(r"AJ(?:\d+|#):")  # AJ381: matches both unnumbered placeholders (AJ#:) and already-numbered comments (AJ12:).
START, END = "<!-- AJ-INDEX-START -->", "<!-- AJ-INDEX-END -->"


def source_files():
    # AJ382: Stable order (sorted relative paths) so numbers only change when comments are added or removed.
    files = [p for p in ROOT.rglob("*") if p.suffix in EXTS and not (set(p.relative_to(ROOT).parts) & SKIP)
             and not any(part.startswith(".") for part in p.relative_to(ROOT).parts)]  # AJ383: hidden folders such as .venv (third-party code) are never touched.
    return sorted(files, key=lambda p: p.relative_to(ROOT).as_posix())


def main():
    n, rows, headerless = 0, [], []
    for f in source_files():
        text = f.read_text(encoding="utf-8")
        out, first = [], True
        for ln, line in enumerate(text.split("\n"), 1):
            m = PAT.search(line)
            if m:
                n += 1
                if first and ln > 3:
                    headerless.append(f)  # AJ384: a file's first AJ comment must be its purpose statement near the top.
                first = False
                line = line[:m.start()] + f"AJ{n}:" + line[m.end():]
                desc = re.sub(r"\s*(\*/|-->)\s*$", "", line[m.start() + len(f"AJ{n}:"):]).strip().replace("|", "\\|")
                rows.append(f"| AJ{n} | `{f.relative_to(ROOT).as_posix()}:{ln}` | {desc} |")
            out.append(line)
        new = "\n".join(out)
        if new != text:
            f.write_text(new, encoding="utf-8", newline="")
    guide = ROOT / "docs" / "CODE_GUIDE.md"
    g = guide.read_text(encoding="utf-8")
    table = "| AJ | File:line | What the comment explains |\n|---|---|---|\n" + "\n".join(rows)
    g = re.sub(re.escape(START) + r".*?" + re.escape(END), START + "\n" + table + "\n" + END, g, flags=re.S)
    guide.write_text(g, encoding="utf-8", newline="")
    print(f"Numbered {n} AJ comments in {len(source_files())} files. Files whose first AJ comment is not at the top: {headerless or 'none'}")


if __name__ == "__main__":
    main()
