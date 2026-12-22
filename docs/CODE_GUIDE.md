# CODE GUIDE - PDF Markup Comparison V1

This guide explains the code in plain language. Every source file starts with an `AJn:` comment saying what the file does, and
`AJ` comments inside the files explain the *reasons* behind decisions (why a result is YELLOW and not GREEN, how repeated tags are
handled, why alignment can fail, and so on). Python uses `# AJn:`, JavaScript `// AJn:`, CSS `/* AJn: */`, HTML `<!-- AJn: -->`.

The numbers are assigned automatically and are unique and sequential across the whole project. After you add or remove an AJ
comment, write it as `AJ#:` and run `python tools\number_aj.py` - it renumbers everything and rebuilds the index at the bottom of this file.

## 1. Folder / file map

```
V1/
  README.md                      how to install and run
  docs/CODE_GUIDE.md             this file
  backend/
    requirements.txt             Python libraries
    app/
      main.py                    creates the web app, serves the frontend
      config.py                  folders, size limits, render scales
      models.py                  Mark and Request records, the four status labels/colours
      db.py                      SQLite storage for jobs and requests
      api/routes.py              all HTTP endpoints (upload, list, edit, override, merge, split, downloads)
      core/
        uploads.py               validates and stores uploaded PDFs
        rendering.py             PDF page -> picture (with or without annotations), crops
        extraction.py            page facts, annotations (marks), words, drawing line segments, flattened-mark fallback
        ocr.py                   replaceable OCR interface (none / Tesseract)
        page_matching.py         decides which updated page belongs to which marked page
        alignment.py             lines up old and new drawings; local matching; local change measurement
        interpretation.py        what shape is this pen mark (X, tick...)? what does this comment ask for?
        grouping.py              groups marks into review requests; guarantees every mark is in a request
        pipeline.py              runs a whole job and saves crops
        review.py                reviewer actions: edit/transcribe+rerun, override, merge, split
      comparison/
        base.py                  PairContext, Verdict, Rule base class, rule registry
        tag_rules.py             tag replace / add / confirm / remove rules
        removal_rules.py         "X over a line" rule
        instruction_rules.py     written instructions, tick marks, handwritten values, unreadable marks (BLUE)
      outputs/
        annotated_pdf.py         coloured boxes + legend on a COPY of the updated PDF
        reports.py               review report as Excel / PDF (with images) and CSV (text only)
    tests/                       pytest tests (synthetic PDFs with known answers + the real samples)
  frontend/
    index.html                   the single page
    css/styles.css               styling
    js/api.js                    fetch wrapper
    js/viewer.js                 synchronised zoom/pan viewer and boxes
    js/app.js                    upload, list/filter, detail panel, reviewer actions
  tools/
    run_samples.py               command-line run of a PDF pair (no browser)
    number_aj.py                 renumbers AJ comments and rebuilds the index below
  storage/                       uploads/, generated/, db/ (created at run time, see README)
```

## 2. The flow from upload to downloads

1. **Upload** - the browser posts both PDFs to `POST /api/jobs`. `core/uploads.py` checks size, the `%PDF` header, that the file opens, is not
   encrypted and has a sane page count. The files are copied to `storage/uploads/<job>/` (originals are never modified).
   A background thread runs `core/pipeline.py`; the browser polls `GET /api/jobs/<job>` for progress.
2. **Page facts** - `extraction.page_info` reads size, rotation, drawing number and title of every page.
3. **Page matching** - `page_matching.match_pages` scores every marked/updated page pair (drawing number, size, look of the clean drawing,
   shared words) and pairs them best-first. Pairs below a threshold stay unmatched and are reported - page order is never trusted alone.
4. **Alignment** - for each pair `comparison/base.PairContext` renders both clean pages (annotations off), and `alignment.align_pages`
   finds the transform old -> new (identity, ORB features, phase correlation - best agreement wins). If agreement is low, `ok=False`
   and every understood request becomes YELLOW.
5. **Marks** - `extraction.extract_marks` reads every annotation (type, colour, rectangle, vertices, text, author, xref). Pages with no
   annotation objects fall back to `detect_flattened_marks` (colour blobs). Text in the *underlying* drawing is read after removing
   annotations from the in-memory copy, so the client's own labels are never mistaken for original drawing text.
6. **Grouping** - `grouping.build_requests`: crossed-out items (X marks) first, then tag annotations, then written comments (with
   nearby shapes attached), then leftovers as ungrouped requests. Every mark ends in exactly one request.
7. **Judging** - `comparison.evaluate_request` picks the rule for the request kind and returns a `Verdict`
   (GREEN / RED / YELLOW / BLUE plus explanation). `pipeline.apply_verdict` stores it.
8. **Crops** - two PNGs per request: the marked page with markup, and the corresponding area of the clean updated page.
9. **Review** - the UI lists requests; `core/review.py` handles edits + rerun, overrides (name and reason required), merge and split.
10. **Downloads** - `outputs/annotated_pdf.py` (annotated copy of the updated PDF), `outputs/reports.py` (`.xlsx` with embedded images,
    `.csv` + images in a ZIP). They are built on demand from the current database state, so reviewer edits are included.

### The four statuses (and why the code is conservative)

| Colour | Meaning | When the code produces it |
|---|---|---|
| GREEN | verified resolved | request understood **and** strong evidence at the mapped location (tag text at the location, line gone while the surroundings still match, newly printed requested dimension with local match) |
| RED | verified unresolved | request understood **and** positive evidence it was ignored (old tag still at the location, line still drawn, nothing added on a trusted blank spot, area unchanged for a clear change request) |
| YELLOW | needs human review | understood, but evidence is missing, ambiguous, or the area was redrawn; alignment failed; design judgement; OCR uncertain |
| BLUE | unreadable | no readable text, no recognisable shape, OCR (if installed) cannot read it. Interpretation and verdict stay **blank** |

"Cannot prove it" never becomes RED, and "looks different" never becomes GREEN.

## 3. Plain-language guide to the libraries

* **FastAPI / Uvicorn** - FastAPI defines the web endpoints and validates data; Uvicorn is the server that runs it.
* **PyMuPDF (`fitz`)** - reads and writes PDFs: annotations, text words, vector drawing commands, renders pages to pictures, and adds
  coloured boxes/notes to the annotated copy.
* **OpenCV (`cv2`)** - image tools: ORB feature matching and phase correlation (alignment), template matching (finding the same
  neighbourhood nearby), morphology (tolerant ink comparison), colour blobs (flattened markups).
* **NumPy** - fast arrays for images and line geometry.
* **openpyxl** - writes the `.xlsx` report and embeds pictures in cells. **Pillow** shrinks crops before embedding.
* **SQLite (`sqlite3`)** - built into Python; stores jobs and requests so results survive restarts.
* **pytest / httpx** - tests (httpx is used by FastAPI's test tooling).
* **PDF viewer** - V1 shows server-rendered page images (1 pixel = 1 PDF point) rather than PDF.js. That keeps overlay boxes
  pixel-exact and zoom/pan trivially synchronised; PDF.js could replace `viewer.js` later without touching the backend.

## 4. How to add a new comparison rule

1. Decide a request **kind** name, e.g. `"dimension_change"`. Make `grouping.py` produce it (or handle an existing kind more finely).
2. Create a class in `backend/app/comparison/` (new file or an existing one):

```python
from .base import Rule, Verdict, register

@register
class MyRule(Rule):
    name = "my_rule v1 (short description)"
    kinds = ("dimension_change",)

    def evaluate(self, req, marks, ctx):
        # ctx.aln.ok              -> were the sheets aligned with confidence? if not, return YELLOW
        # ctx.locate(rect)        -> Loc(rect=mapped rect in the update, local_ok, score, blank, shift)
        # ctx.change(rect, shift) -> how much ink was removed/added in that area
        # ctx.u_words / ctx.m_words -> words of updated / original drawing (visible coordinates)
        # ctx.segments()          -> line segments of the original drawing
        if not ctx.aln.ok:
            return Verdict("YELLOW", interpreted="...", method=self.name, reason="could not align the sheets")
        ...
        return Verdict("GREEN", interpreted="...", method=self.name, updated_rect=loc.rect,
                       evidence="what proves it", explanation="plain-language sentence")
```
3. Import the module in `comparison/__init__.py` so `@register` runs.
4. Follow the rules: GREEN only with strong evidence at the mapped location; RED only with positive evidence; otherwise YELLOW with a
   reason. Return `interpreted` for everything except BLUE.
5. Add a test in `backend/tests/` (the synthetic PDF builder in `tests/helpers.py` makes small known drawings), add `AJ#:` comments,
   and run `python tools\number_aj.py`.

## 5. AJ index

<!-- AJ-INDEX-START -->
| AJ | File:line | What the comment explains |
|---|---|---|
| AJ1 | `backend/app/__init__.py:1` | Marks this folder as a Python package so its modules can be imported. |
| AJ2 | `backend/app/api/__init__.py:1` | Marks this folder as a Python package so its modules can be imported. |
| AJ3 | `backend/app/api/routes.py:1` | This file is the HTTP API (FastAPI): upload, progress, request list, page images, crops, review actions, downloads. |
| AJ4 | `backend/app/api/routes.py:4` | FileResponse streams generated files; Response returns raw PNG bytes. |
| AJ5 | `backend/app/api/routes.py:5` | pydantic validates JSON bodies for the edit/override/merge/split endpoints. |
| AJ6 | `backend/app/api/routes.py:27` | Receives both PDFs, validates them (400 with a readable message on failure) and starts processing in a thread |
| AJ7 | `backend/app/api/routes.py:28` | so the browser can poll progress instead of waiting on one long request. |
| AJ8 | `backend/app/api/routes.py:70` | The viewers show server-rendered page images at 1 px = 1 PDF point, so overlay boxes use PDF coordinates directly. |
| AJ9 | `backend/app/api/routes.py:87` | blocks ../ path tricks. |
| AJ10 | `backend/app/api/routes.py:151` | One endpoint for the review report; the user picks the format (xlsx, csv or pdf) in the download menu. |
| AJ11 | `backend/app/comparison/__init__.py:1` | Importing these modules runs their @register decorators, which fills the rule list in base.RULES. |
| AJ12 | `backend/app/comparison/base.py:1` | This file defines the PairContext (everything a rule needs about one marked/updated page pair), the Verdict a rule |
| AJ13 | `backend/app/comparison/base.py:2` | returns, and the rule registry. To add a new comparison rule you only write a class and decorate it with @register. |
| AJ14 | `backend/app/comparison/base.py:11` | keeps pixel and point coordinates identical. |
| AJ15 | `backend/app/comparison/base.py:16` | What a rule decided. status is one of GREEN / RED / YELLOW / BLUE (see models.STATUS_LABELS).""" |
| AJ16 | `backend/app/comparison/base.py:18` | left blank only for BLUE. |
| AJ17 | `backend/app/comparison/base.py:21` | for GREEN/RED |
| AJ18 | `backend/app/comparison/base.py:22` | for YELLOW/BLUE |
| AJ19 | `backend/app/comparison/base.py:30` | A marked rectangle mapped into the updated drawing, with the confidence of that mapping.""" |
| AJ20 | `backend/app/comparison/base.py:31` | best estimate of the location in the update (global mapping + local shift if trusted) |
| AJ21 | `backend/app/comparison/base.py:33` | the clean old surroundings were found again nearby (score >= 0.6) -> mapping is trustworthy |
| AJ22 | `backend/app/comparison/base.py:35` | the old surroundings contain almost no ink, so local matching is impossible |
| AJ23 | `backend/app/comparison/base.py:40` | Built once per page pair: renders both clean pages, aligns them, and offers mapping/lookup helpers.""" |
| AJ24 | `backend/app/comparison/base.py:44` | annots=False -> the ORIGINAL drawing without client marks. |
| AJ25 | `backend/app/comparison/base.py:51` | Line segments of the marked page's underlying drawing, computed on first use (can take a second on big sheets). |
| AJ26 | `backend/app/comparison/base.py:57` | Maps a marked-page rectangle to the updated page. The global transform gives a first guess; local_refine |
| AJ27 | `backend/app/comparison/base.py:58` | corrects small shifts and reports whether the neighbourhood matches the old one (local_ok). |
| AJ28 | `backend/app/comparison/base.py:70` | Words whose centre lies within a tx x ty tolerance of the rectangle's centre; returns (text, rect, dx, dy). |
| AJ29 | `backend/app/comparison/base.py:81` | Base class. A rule declares which request kinds it handles and implements evaluate(req, marks, ctx).""" |
| AJ30 | `backend/app/comparison/base.py:89` | registry filled by @register at import time (see comparison/__init__.py). |
| AJ31 | `backend/app/comparison/base.py:98` | Finds the first rule that handles the request kind. Unknown kinds fall back to a YELLOW verdict, never to GREEN/RED. |
| AJ32 | `backend/app/comparison/instruction_rules.py:1` | This file handles written instructions, tick marks and unreadable marks. Written instructions are the hardest |
| AJ33 | `backend/app/comparison/instruction_rules.py:2` | category (they are design judgements), so this rule is deliberately cautious. |
| AJ34 | `backend/app/comparison/instruction_rules.py:15` | defensive: an "instruction" without readable text is really an unreadable mark. |
| AJ35 | `backend/app/comparison/instruction_rules.py:23` | giant regions (a whole sheet) say nothing about one comment. |
| AJ36 | `backend/app/comparison/instruction_rules.py:27` | a huge union of clouds says little; focus on where the arrow points. |
| AJ37 | `backend/app/comparison/instruction_rules.py:34` | Printed-dimension evidence: "make it 500mm" is supported when the number 500 now appears near the target |
| AJ38 | `backend/app/comparison/instruction_rules.py:35` | but did not appear there in the original, AND the drawing really changed there. Still requires local alignment. |
| AJ39 | `backend/app/comparison/instruction_rules.py:48` | WHY RED: only when the comment demands a visible change, the original neighbourhood was found again with a very |
| AJ40 | `backend/app/comparison/instruction_rules.py:49` | high match, and essentially nothing changed there. That is positive evidence the request was ignored. |
| AJ41 | `backend/app/comparison/instruction_rules.py:56` | Everything else is YELLOW: the request is understood but whether the change matches the wording is a design |
| AJ42 | `backend/app/comparison/instruction_rules.py:57` | judgement, or the area could not be reliably located. |
| AJ43 | `backend/app/comparison/instruction_rules.py:67` | A box is drawn only when the local match proves we found the right place; otherwise the location is reported as |
| AJ44 | `backend/app/comparison/instruction_rules.py:68` | "not mapped" (approximate guess kept in findings) instead of inventing a precise position. |
| AJ45 | `backend/app/comparison/instruction_rules.py:80` | A tick has no fixed meaning in practice (approved? done? check this?), so it can never be GREEN or RED. |
| AJ46 | `backend/app/comparison/instruction_rules.py:95` | The handwriting comes from annotation data only (no OCR confirmation) and the covered item is unknown, so the |
| AJ47 | `backend/app/comparison/instruction_rules.py:96` | strongest honest answer is YELLOW together with how much the area changed. |
| AJ48 | `backend/app/comparison/instruction_rules.py:108` | Before giving up we try OCR on a high-resolution crop. OCR output is never trusted as certain: below 85% |
| AJ49 | `backend/app/comparison/instruction_rules.py:109` | confidence the result is capped at YELLOW so a misread can never turn into GREEN or RED. |
| AJ50 | `backend/app/comparison/instruction_rules.py:127` | WHY BLUE: the annotation data holds no readable text, no recognisable shape is attached, and OCR (if any) |
| AJ51 | `backend/app/comparison/instruction_rules.py:128` | could not read the crop. We keep the interpretation and verdict BLANK so nobody mistakes this for a result. |
| AJ52 | `backend/app/comparison/instruction_rules.py:135` | UnreadableRule is registered by hand because InstructionRule instantiates it directly above. |
| AJ53 | `backend/app/comparison/removal_rules.py:1` | This file checks "X over a line/object": find the line under the X in the ORIGINAL drawing, then test whether that |
| AJ54 | `backend/app/comparison/removal_rules.py:2` | same line is still drawn at the corresponding place in the UPDATE. |
| AJ55 | `backend/app/comparison/removal_rules.py:9` | Distance from point (cx,cy) to each segment, vectorised with numpy for speed on tens of thousands of segments. |
| AJ56 | `backend/app/comparison/removal_rules.py:18` | Lines that pass through the middle of the X, merged into "objects": segments with the same direction and the |
| AJ57 | `backend/app/comparison/removal_rules.py:19` | same offset are one object (a dashed or split line). Returns (objects, curve_count). |
| AJ58 | `backend/app/comparison/removal_rules.py:26` | must pass close to the X centre and be long enough to be "the line". |
| AJ59 | `backend/app/comparison/removal_rules.py:43` | Fraction of sample points that sit on (or within ~1.5 px of) dark ink in the image. |
| AJ60 | `backend/app/comparison/removal_rules.py:66` | WHY YELLOW FOR AMBIGUITY: with several lines under the X (hatching, double wall lines, arcs) we cannot know |
| AJ61 | `backend/app/comparison/removal_rules.py:67` | which one the client meant, and a wrong guess could produce a false GREEN or RED. |
| AJ62 | `backend/app/comparison/removal_rules.py:79` | point on the line closest to the X centre |
| AJ63 | `backend/app/comparison/tag_rules.py:1` | This file checks tag requests: replace a tag, add a tag at a blank spot, confirm a tag, remove a tag or label. |
| AJ64 | `backend/app/comparison/tag_rules.py:2` | The key principle is LOCATION: a tag counts only if it is found at the mapped place. The same tag text elsewhere on the |
| AJ65 | `backend/app/comparison/tag_rules.py:3` | sheet (very common, e.g. many MT-201 tags) is never accepted as proof. |
| AJ66 | `backend/app/comparison/tag_rules.py:24` | WHY YELLOW HERE: if the two sheets could not be aligned, we do not know where the marked spot is in the update, |
| AJ67 | `backend/app/comparison/tag_rules.py:25` | so any "found / not found" answer would be a guess. We understand the request, so it is YELLOW, not BLUE. |
| AJ68 | `backend/app/comparison/tag_rules.py:33` | a blank-spot request needs a wider look to find enough surrounding drawing to match. |
| AJ69 | `backend/app/comparison/tag_rules.py:57` | for a confirm request the other words under the box are just neighbours. |
| AJ70 | `backend/app/comparison/tag_rules.py:82` | tag_add - the original was blank at this spot, so we look for the requested tag, and for ANY new ink. |
| AJ71 | `backend/app/comparison/tag_rules.py:92` | WHY RED NEEDS local_ok: "nothing is there" only proves the request was ignored if the surroundings still match |
| AJ72 | `backend/app/comparison/tag_rules.py:93` | the original (local_ok). If the area was redrawn, the blank spot may simply no longer correspond to the marked spot. |
| AJ73 | `backend/app/comparison/tag_rules.py:94` | an empty neighbourhood cannot be matched locally; fall back to the strong whole-page alignment. |
| AJ74 | `backend/app/config.py:1` | This file holds every setting (folders, size limits, scales) in ONE place so nothing is hard-coded elsewhere. |
| AJ75 | `backend/app/config.py:2` | pathlib gives safe, Windows-friendly file paths without string gluing. |
| AJ76 | `backend/app/config.py:4` | ROOT is the V1 folder. This file is V1/backend/app/config.py, so three parents up is V1. |
| AJ77 | `backend/app/config.py:7` | uploaded PDFs are copied here, one sub-folder per job, and never modified. |
| AJ78 | `backend/app/config.py:8` | crops, annotated PDF copies and reports are written here. |
| AJ79 | `backend/app/config.py:9` | the SQLite file that remembers jobs and review requests. |
| AJ80 | `backend/app/config.py:12` | A0 drawings can be big, but an unlimited upload would let one request exhaust the disk. |
| AJ81 | `backend/app/config.py:13` | bounds processing time for a single job. |
| AJ82 | `backend/app/config.py:15` | viewer images are rendered at 1 pixel per PDF point so overlay boxes use plain PDF coordinates. |
| AJ83 | `backend/app/config.py:16` | comparison images use the same scale; thin CAD lines would vanish at lower resolution. |
| AJ84 | `backend/app/config.py:17` | global alignment runs on a half-size copy purely for speed. |
| AJ85 | `backend/app/config.py:19` | make sure the storage folders exist before anything writes to them. |
| AJ86 | `backend/app/core/__init__.py:1` | Marks this folder as a Python package so its modules can be imported. |
| AJ87 | `backend/app/core/alignment.py:1` | This file lines up the OLD baseline drawing with the UPDATED drawing so a marked location can be mapped to the right |
| AJ88 | `backend/app/core/alignment.py:2` | place in the update. If it cannot line them up with confidence it says so, and every request becomes YELLOW. |
| AJ89 | `backend/app/core/alignment.py:3` | OpenCV provides feature matching (ORB), phase correlation and template matching. |
| AJ90 | `backend/app/core/alignment.py:13` | How much of the old drawing's ink lands on ink in the new drawing after applying transform M. 0..1. |
| AJ91 | `backend/app/core/alignment.py:19` | a little tolerance for anti-aliasing differences. |
| AJ92 | `backend/app/core/alignment.py:24` | Holds the old->new affine transform in PDF points plus how trustworthy it is.""" |
| AJ93 | `backend/app/core/alignment.py:34` | Maps all four corners and returns their bounding box (handles small rotation). |
| AJ94 | `backend/app/core/alignment.py:44` | Tries several ways to find the transform and keeps the one that makes the drawings agree best: |
| AJ95 | `backend/app/core/alignment.py:45` | identity (pages already coincide), ORB features + RANSAC (handles shift/scale/small rotation), |
| AJ96 | `backend/app/core/alignment.py:46` | phase correlation (pure shift, robust on repetitive CAD lines). |
| AJ97 | `backend/app/core/alignment.py:53` | feature-based candidate |
| AJ98 | `backend/app/core/alignment.py:66` | a wildly different scale means a bad fit, not a real drawing change. |
| AJ99 | `backend/app/core/alignment.py:71` | phase-correlation candidates; both shift signs are scored so a sign mix-up cannot hurt. |
| AJ100 | `backend/app/core/alignment.py:80` | prefer identity on ties (fewer moving parts). |
| AJ101 | `backend/app/core/alignment.py:82` | translation was measured in half-scale pixels; convert to PDF points (the linear part is scale-free). |
| AJ102 | `backend/app/core/alignment.py:91` | A second, LOCAL alignment: take the clean old picture around the marked rect and look for the best match near |
| AJ103 | `backend/app/core/alignment.py:92` | where the global transform says it should be. This catches small local shifts and tells us how much the |
| AJ104 | `backend/app/core/alignment.py:93` | surrounding drawing still resembles the original (a low score means "the area was redrawn", so absence of an |
| AJ105 | `backend/app/core/alignment.py:94` | item is NOT proof it was removed). Returns dict(dx, dy, score, blank). |
| AJ106 | `backend/app/core/alignment.py:99` | nothing to match against; location cannot be verified locally. |
| AJ107 | `backend/app/core/alignment.py:107` | blurred inverted ink tolerates hairline anti-aliasing differences. |
| AJ108 | `backend/app/core/alignment.py:110` | shift relative to the globally-mapped position (new patch top-left minus where global mapping put it) |
| AJ109 | `backend/app/core/alignment.py:115` | Compares the clean old region with the corresponding new region (using global mapping + local shift). |
| AJ110 | `backend/app/core/alignment.py:116` | removed = old ink with no new ink nearby; added = new ink with no old ink nearby. |
| AJ111 | `backend/app/core/alignment.py:129` | threshold 215 also counts light-grey hatch/contour lines, so a re-hatched area is seen as changed. |
| AJ112 | `backend/app/core/alignment.py:134` | gray_diff = average brightness difference. Solid fills such as a "poche" count as ink in BOTH pictures, so changing |
| AJ113 | `backend/app/core/alignment.py:135` | only a fill's darkness would leave the ink masks identical; the brightness difference catches that case. |
| AJ114 | `backend/app/core/extraction.py:1` | This file reads the PDFs: page facts (size, drawing number, words), client annotations (marks), and drawing line segments. |
| AJ115 | `backend/app/core/extraction.py:3` | PyMuPDF exposes annotations, text words and vector drawing commands. |
| AJ116 | `backend/app/core/extraction.py:5` | OpenCV finds coloured blobs when a markup has been flattened into the page pixels. |
| AJ117 | `backend/app/core/extraction.py:9` | finishes/tags look like MT-201, SF-209, ID-208; this regex recognises them. |
| AJ118 | `backend/app/core/extraction.py:10` | drawing numbers look like JNU-GAC-T01-XX-DR-ID-203012. |
| AJ119 | `backend/app/core/extraction.py:12` | Map of PDF annotation type names to our simpler mark kinds. |
| AJ120 | `backend/app/core/extraction.py:16` | these are not client markups (links, form fields, popup windows). |
| AJ121 | `backend/app/core/extraction.py:24` | Words (x0,y0,x1,y1,text) of the page's own content in VISIBLE coordinates (annotation text excluded, rotation applied). |
| AJ122 | `backend/app/core/extraction.py:25` | Done in an isolated worker process; see core/isolated.py for why. |
| AJ123 | `backend/app/core/extraction.py:30` | Facts used for page matching and reporting: size, rotation, drawing number, title, text and annotation counts. |
| AJ124 | `backend/app/core/extraction.py:34` | count BEFORE page_words strips them |
| AJ125 | `backend/app/core/extraction.py:38` | the most repeated long code is the sheet number. |
| AJ126 | `backend/app/core/extraction.py:42` | title blocks have a "DRAWING TITLE:" label; the title words sit just below it, so pick them by position. |
| AJ127 | `backend/app/core/extraction.py:54` | Picks the annotation's stroke colour (or fill) as an RGB list; grey/CMYK are converted roughly. |
| AJ128 | `backend/app/core/extraction.py:70` | Normalises annotation vertices into a list of strokes (Ink already is; others become one stroke). |
| AJ129 | `backend/app/core/extraction.py:80` | Reads every real markup annotation on one page into Mark records (nothing is dropped silently). |
| AJ130 | `backend/app/core/extraction.py:89` | PyMuPDF reports annotation geometry UNROTATED; multiply to get visible coordinates (no-op when /Rotate is 0). |
| AJ131 | `backend/app/core/extraction.py:103` | FALLBACK for flattened markups: when a page has no annotation objects, saturated coloured blobs on an otherwise |
| AJ132 | `backend/app/core/extraction.py:104` | black-and-white drawing are probably the client's pen marks. They become Mark(kind="flattened") and, because their |
| AJ133 | `backend/app/core/extraction.py:105` | meaning cannot be read without OCR, usually end up BLUE (never silently dropped). |
| AJ134 | `backend/app/core/extraction.py:121` | Collects straight line segments of the underlying drawing (from vector commands) as an array |
| AJ135 | `backend/app/core/extraction.py:122` | [x0,y0,x1,y1,width]. The "X over a line" rule uses it to find which line lies under the client's X. |
| AJ136 | `backend/app/core/extraction.py:127` | remove the client's markup from the in-memory copy so only the ORIGINAL drawing's lines remain (never saved). |
| AJ137 | `backend/app/core/extraction.py:141` | curves are approximated by their chord; the rule treats them as "curved", not a clean line. |
| AJ138 | `backend/app/core/extraction.py:143` | negative width flags a curve chord. |
| AJ139 | `backend/app/core/extraction.py:149` | Public entry points. Each one runs its _implementation inside the isolated worker (see core/isolated.py). |
| AJ140 | `backend/app/core/grouping.py:1` | This file groups related marks into review requests (e.g. crossed-out old tag + new tag = ONE request) and |
| AJ141 | `backend/app/core/grouping.py:2` | guarantees that every mark ends up in exactly one request, so no comment is silently omitted. |
| AJ142 | `backend/app/core/grouping.py:10` | Gap between two rectangles (0 if they touch or overlap). |
| AJ143 | `backend/app/core/grouping.py:21` | Fraction of a word's box that lies inside a rectangle; decides which base text sits "under" a mark. |
| AJ144 | `backend/app/core/grouping.py:28` | Base-drawing words covered by a mark's rectangle, best covered first. |
| AJ145 | `backend/app/core/grouping.py:34` | A FreeText callout stores its pointing end first; that point is what the client is pointing AT. |
| AJ146 | `backend/app/core/grouping.py:41` | Connected groups of shape marks that touch or nearly touch each other (e.g. the strokes of one hand-drawn sketch). |
| AJ147 | `backend/app/core/grouping.py:60` | Main grouping function. Inputs: all marks of ONE marked page and that page's base words (visible coords). |
| AJ148 | `backend/app/core/grouping.py:61` | Output: a list of Request objects covering every mark exactly once.""" |
| AJ149 | `backend/app/core/grouping.py:62` | classify ink strokes first; later steps depend on knowing which strokes are X marks. |
| AJ150 | `backend/app/core/grouping.py:78` | STEP 1 - crossed-out things (ink X marks and strike-throughs). What lies under the X decides the request type. |
| AJ151 | `backend/app/core/grouping.py:85` | a nearby coloured tag annotation is read as the replacement for the crossed-out tag. |
| AJ152 | `backend/app/core/grouping.py:97` | nothing readable underneath, so the X is aimed at a line or object of the drawing. |
| AJ153 | `backend/app/core/grouping.py:101` | STEP 2 - tag annotations that were not paired with an X: replace / add / confirm decided by what is underneath. |
| AJ154 | `backend/app/core/grouping.py:114` | the requested tag is already printed under the mark (others are just neighbours caught by the box). |
| AJ155 | `backend/app/core/grouping.py:121` | STEP 3 - written comments become "seeds"; unreadable FreeText stays a loose shape for later handling. |
| AJ156 | `backend/app/core/grouping.py:126` | STEP 4 - loose shape marks form connected components; each component joins the nearest comment whose pointer |
| AJ157 | `backend/app/core/grouping.py:127` | (or box) is close enough. A component that carries its own handwriting (alphanumeric ink over a stamp) is its own request. |
| AJ158 | `backend/app/core/grouping.py:132` | a small white stamp with a handwritten character on it = a value written over a covered symbol. |
| AJ159 | `backend/app/core/grouping.py:149` | no comment is near these shapes -> "ungrouped mark", still listed and checked. |
| AJ160 | `backend/app/core/grouping.py:172` | the point the comment's arrow touches; used to keep the compared area small. |
| AJ161 | `backend/app/core/grouping.py:177` | STEP 5 - safety net: any mark that still belongs to no request becomes its own ungrouped request. |
| AJ162 | `backend/app/core/grouping.py:183` | reading order: top-to-bottom bands, then left-to-right. |
| AJ163 | `backend/app/core/interpretation.py:1` | This file turns raw markup into MEANING: what shape did the client draw (X, tick...) and what does a comment ask for. |
| AJ164 | `backend/app/core/interpretation.py:4` | approxPolyDP simplifies a hand-drawn stroke so we can count its corners. |
| AJ165 | `backend/app/core/interpretation.py:6` | Keyword families, tested in this order (a comment like "remove and re-add" is classed as the first match, "remove"). |
| AJ166 | `backend/app/core/interpretation.py:19` | A comment is "readable" if it has at least two letters/digits and they make up most of the characters. |
| AJ167 | `backend/app/core/interpretation.py:20` | Punctuation-only content such as ".", "-" or "*" (typical for ink strokes) is NOT readable text. |
| AJ168 | `backend/app/core/interpretation.py:27` | Understands a written instruction: the action family, whether it demands a visible change, and any printed |
| AJ169 | `backend/app/core/interpretation.py:28` | dimensions (e.g. 500mm, 900MM) that can later be searched for in the updated drawing. |
| AJ170 | `backend/app/core/interpretation.py:40` | A plain-language restatement. It quotes the comment instead of inventing details the client did not give. |
| AJ171 | `backend/app/core/interpretation.py:47` | True when segment p1-p2 properly crosses segment p3-p4 (used to detect the crossing strokes of an X). |
| AJ172 | `backend/app/core/interpretation.py:54` | Classifies a pen mark as "x" (cross-out), "tick", "line" or "scribble". The PDF "content" of an ink annotation |
| AJ173 | `backend/app/core/interpretation.py:55` | is only a weak hint (often a single recognised character), so geometry decides; "x" content is accepted as extra support. |
| AJ174 | `backend/app/core/interpretation.py:66` | a recognised digit/letter such as "4" has crossing strokes too, but it is NOT a cross-out. |
| AJ175 | `backend/app/core/interpretation.py:76` | sharp bend (< ~110 degrees) at the middle corner = a tick / check mark. |
| AJ176 | `backend/app/core/isolated.py:1` | This file runs the PDF operations that can crash the native MuPDF engine (rendering pages, reading clean text) inside a |
| AJ177 | `backend/app/core/isolated.py:2` | separate worker process. On the supplied "Markup 01.pdf" PyMuPDF/MuPDF sometimes corrupts memory after repeated renders and |
| AJ178 | `backend/app/core/isolated.py:3` | kills the whole Python process. In a worker, a crash only kills the worker: the call is simply retried in a fresh one. |
| AJ179 | `backend/app/core/isolated.py:5` | "spawn" gives each worker a brand-new interpreter with clean memory. |
| AJ180 | `backend/app/core/isolated.py:11` | Worker-side function (must live at module level so it can be sent to the worker). Renders one page. |
| AJ181 | `backend/app/core/isolated.py:27` | Worker-side: words of the page's OWN content. Annotations are deleted from the in-memory copy first because PyMuPDF |
| AJ182 | `backend/app/core/isolated.py:28` | also reports text typed inside annotations (the client's labels), which must not look like original drawing text. |
| AJ183 | `backend/app/core/isolated.py:29` | Coordinates are converted to VISIBLE ones (rotation_matrix) so they line up with rendered pictures. |
| AJ184 | `backend/app/core/isolated.py:50` | Runs once inside each worker. Code already running in a worker must call functions directly, never start another pool. |
| AJ185 | `backend/app/core/isolated.py:56` | Worker-side: runs "package.module:function" with the given arguments, so any PyMuPDF-using function can be isolated. |
| AJ186 | `backend/app/core/isolated.py:63` | Public helper: run the function named by spec in the worker (or directly when already inside the worker). |
| AJ187 | `backend/app/core/isolated.py:70` | one job at a time talks to the single worker, which also keeps memory use predictable. |
| AJ188 | `backend/app/core/isolated.py:74` | Sends fn(*args) to the worker. If the worker dies (BrokenProcessPool) a new one is started and the call retried. |
| AJ189 | `backend/app/core/isolated.py:75` | Workers also retire after a few tasks (max_tasks_per_child) so memory corruption cannot build up. |
| AJ190 | `backend/app/core/ocr.py:1` | This file hides OCR behind a small interface so the engine can be swapped (Tesseract, a cloud OCR, an AI vision model). |
| AJ191 | `backend/app/core/ocr.py:2` | shutil.which tells us whether the Tesseract program is installed, without crashing if it is not. |
| AJ192 | `backend/app/core/ocr.py:7` | Any OCR backend only has to provide read(image) -> (text, confidence 0..1).""" |
| AJ193 | `backend/app/core/ocr.py:14` | Used when no OCR is installed. It returns nothing, so unreadable marks honestly stay BLUE.""" |
| AJ194 | `backend/app/core/ocr.py:22` | Optional engine. Confidence is kept so uncertain readings are never presented as certain.""" |
| AJ195 | `backend/app/core/ocr.py:26` | imported lazily because it is an optional dependency. |
| AJ196 | `backend/app/core/ocr.py:38` | Picks Tesseract when both the Python wrapper and the program exist; otherwise falls back to NullOcr. |
| AJ197 | `backend/app/core/page_matching.py:1` | This file decides which updated page corresponds to which marked page. It never trusts page order alone. |
| AJ198 | `backend/app/core/page_matching.py:8` | A small greyscale picture of the clean drawing; used to compare overall page appearance. |
| AJ199 | `backend/app/core/page_matching.py:12` | invert so ink is "high" and blank paper is zero. |
| AJ200 | `backend/app/core/page_matching.py:16` | Normalised correlation of two thumbnails, forgiving small shifts by blurring first. 0 = unrelated, 1 = identical. |
| AJ201 | `backend/app/core/page_matching.py:26` | Weighted blend of four independent clues: same drawing number, same page size, similar look, shared words. |
| AJ202 | `backend/app/core/page_matching.py:39` | Greedy best-first matching. Returns (pairs, unmatched_marked_indexes, unmatched_updated_indexes). |
| AJ203 | `backend/app/core/page_matching.py:40` | A pair below the threshold is NOT forced: an unmatched page is reported so the reviewer sees the problem. |
| AJ204 | `backend/app/core/pipeline.py:1` | This file is the conductor: it runs the whole job (match pages, align, extract marks, group, judge, crop, save) and |
| AJ205 | `backend/app/core/pipeline.py:2` | reports progress. Re-judging a single request later (after a reviewer edit) reuses the same helper functions. |
| AJ206 | `backend/app/core/pipeline.py:16` | in-memory cache of PairContext per (job, pair); building one renders and aligns two A0 pages (a few seconds). |
| AJ207 | `backend/app/core/pipeline.py:26` | Returns (or rebuilds after a server restart) the comparison context for one matched page pair. |
| AJ208 | `backend/app/core/pipeline.py:35` | Copies a rule's verdict onto the request and fills a plain-language explanation for every status. |
| AJ209 | `backend/app/core/pipeline.py:50` | BLUE keeps interpretation and verdict blank by definition. |
| AJ210 | `backend/app/core/pipeline.py:54` | Judges one request. With no matched updated page there is nothing to compare, so understood requests are YELLOW. |
| AJ211 | `backend/app/core/pipeline.py:65` | Saves two pictures per request: the marked PDF around the markup (annotations visible) and the matching updated area. |
| AJ212 | `backend/app/core/pipeline.py:76` | centre the updated crop on the verdict location so the picture shows what was judged. |
| AJ213 | `backend/app/core/pipeline.py:90` | Public entry point. The whole job runs in an isolated worker process; if the worker dies or the job ends in an error |
| AJ214 | `backend/app/core/pipeline.py:91` | (this machine's security software sometimes corrupts memory in the PDF engine, giving random crashes) the job is |
| AJ215 | `backend/app/core/pipeline.py:92` | simply retried up to 4 times from the start. Results are always rebuilt from scratch, so a retry is safe. |
| AJ216 | `backend/app/core/pipeline.py:107` | Whole-job processing. Any exception is caught, stored on the job and shown to the user as a clear error message. |
| AJ217 | `backend/app/core/pipeline.py:131` | no annotation objects at all -> maybe a flattened/scanned markup; try colour detection. |
| AJ218 | `backend/app/core/pipeline.py:142` | global, unique, human-friendly review id assigned in reading order. |
| AJ219 | `backend/app/core/rendering.py:1` | This file turns PDF pages into pictures (numpy arrays or PNG bytes), with or without the client's annotations. |
| AJ220 | `backend/app/core/rendering.py:2` | the actual PyMuPDF rendering happens in a worker process (see isolated.py); annots=False gives the clean baseline drawing. |
| AJ221 | `backend/app/core/rendering.py:3` | numpy arrays are the common format that OpenCV and the comparison code work on. |
| AJ222 | `backend/app/core/rendering.py:4` | OpenCV is used here only to colour-convert images. |
| AJ223 | `backend/app/core/rendering.py:8` | Grey image (0=black, 255=white) used for alignment and line/ink comparisons. |
| AJ224 | `backend/app/core/rendering.py:14` | Colour image in OpenCV's BGR order, used for colour-based detection of flattened markups and for OCR crops. |
| AJ225 | `backend/app/core/rendering.py:20` | PNG bytes for the browser viewer, crops and Excel images. clip is in VISIBLE page coordinates, like annotations and words. |
| AJ226 | `backend/app/core/rendering.py:25` | Picks a render scale so that a small crop is sharp but a big one does not become huge. |
| AJ227 | `backend/app/core/review.py:1` | This file holds reviewer actions: edit/transcribe and rerun a request, override a status, merge and split requests. |
| AJ228 | `backend/app/core/review.py:2` | A reviewer override NEVER deletes the machine verdict; both are stored so the audit trail stays honest. |
| AJ229 | `backend/app/core/review.py:14` | Turned into an HTTP 400 by the API.""" |
| AJ230 | `backend/app/core/review.py:27` | Applies reviewer edits (transcription, comment text, original/requested tag, interpreted text) and re-judges the request. |
| AJ231 | `backend/app/core/review.py:38` | The transcription is applied AFTER the plain comment edit, so an empty comment box in the form can never wipe it out. |
| AJ232 | `backend/app/core/review.py:41` | a transcription replaces the unreadable/misread text before re-judging. |
| AJ233 | `backend/app/core/review.py:45` | A tag typed by the reviewer turns the request into a tag request judged by the strict tag rule. |
| AJ234 | `backend/app/core/review.py:65` | Manual status override; a reviewer name and a reason are mandatory so every override can be audited later. |
| AJ235 | `backend/app/core/review.py:93` | Merges several requests (same page pair) into one instruction request whose text is the combined comments. |
| AJ236 | `backend/app/core/review.py:114` | Splits chosen marks out of a request. Both halves are regrouped from scratch by the normal grouping logic. |
| AJ237 | `backend/app/core/uploads.py:1` | This file validates uploaded PDFs (type, size, structure) and stores them safely under V1/storage/uploads. |
| AJ238 | `backend/app/core/uploads.py:2` | random job ids stop users guessing other jobs and avoid file-name clashes. |
| AJ239 | `backend/app/core/uploads.py:3` | PyMuPDF opens the PDF; if it cannot parse it, the upload is rejected instead of crashing later. |
| AJ240 | `backend/app/core/uploads.py:9` | Raised with a human-readable message that the API turns into an HTTP 400 response.""" |
| AJ241 | `backend/app/core/uploads.py:13` | Opens the bytes with PyMuPDF (in the isolated worker, see core/isolated.py) and returns (pages, needs_password). |
| AJ242 | `backend/app/core/uploads.py:22` | Checks size, the %PDF header, encryption and page count. Returns the page count. |
| AJ243 | `backend/app/core/uploads.py:31` | any parser failure means a corrupt or hostile file; report it plainly. |
| AJ244 | `backend/app/core/uploads.py:43` | Validates both files, then writes them to uploads/<job_id>/. Returns (job_id, marked_path, updated_path). |
| AJ245 | `backend/app/core/uploads.py:49` | fixed internal names avoid path-traversal tricks; the display names are kept in the job record. |
| AJ246 | `backend/app/db.py:1` | This file stores jobs and review requests in SQLite so results survive a server restart. |
| AJ247 | `backend/app/db.py:2` | sqlite3 is built into Python, so no database server is needed. |
| AJ248 | `backend/app/db.py:6` | the background worker and API threads share one connection; a lock avoids write collisions. |
| AJ249 | `backend/app/db.py:14` | Jobs hold progress, file names, page pairs and marks as one JSON document (simple and flexible). |
| AJ250 | `backend/app/db.py:27` | Small helper used by the worker thread to report progress. |
| AJ251 | `backend/app/db.py:42` | Used by the pipeline and by split/merge, which change the whole set of requests at once. |
| AJ252 | `backend/app/main.py:1` | This file creates the FastAPI application: it mounts the API and serves the frontend files from V1/frontend. |
| AJ253 | `backend/app/main.py:3` | serves the HTML/CSS/JS files so no separate web server is needed. |
| AJ254 | `backend/app/main.py:13` | Browsers cache the page files heuristically, so after a UI change they kept showing the old screen. Forcing a |
| AJ255 | `backend/app/main.py:14` | re-check on every load makes the newest HTML/JS/CSS appear on a normal refresh. |
| AJ256 | `backend/app/main.py:19` | mounted last so /api/* routes win. |
| AJ257 | `backend/app/models.py:1` | This file defines the data shapes (Mark, Request) and the four status labels used by every other module. |
| AJ258 | `backend/app/models.py:2` | dataclasses give typed records that convert to JSON dicts easily. |
| AJ259 | `backend/app/models.py:4` | The four result types. Keys are the exact colour names the UI, PDF and reports must use. |
| AJ260 | `backend/app/models.py:11` | RGB (0..1) used for boxes in the annotated PDF; the web UI uses matching CSS colours. |
| AJ261 | `backend/app/models.py:17` | One piece of client markup (an annotation or a detected flattened mark).""" |
| AJ262 | `backend/app/models.py:19` | 0-based page index in the MARKED pdf. |
| AJ263 | `backend/app/models.py:20` | freetext, ink, line, region, polyline, stamp, note, strike, flattened ... |
| AJ264 | `backend/app/models.py:21` | the raw PDF annotation type name, e.g. "FreeText". |
| AJ265 | `backend/app/models.py:23` | [x0,y0,x1,y1] in visible PDF points of the marked page. |
| AJ266 | `backend/app/models.py:24` | list of strokes, each a list of [x,y]. |
| AJ267 | `backend/app/models.py:27` | PDF object id of the annotation (identifier). |
| AJ268 | `backend/app/models.py:28` | for ink: x, tick, line, scribble. |
| AJ269 | `backend/app/models.py:29` | "annotation" or "flattened" (found by colour detection). |
| AJ270 | `backend/app/models.py:34` | One review request = one or more related marks plus the verdict about them.""" |
| AJ271 | `backend/app/models.py:37` | index of the matched page pair; -1 when the page could not be matched. |
| AJ272 | `backend/app/models.py:41` | tag_replace, tag_add, tag_confirm, tag_remove, label_remove, object_remove, instruction, approval, unreadable |
| AJ273 | `backend/app/models.py:42` | original comment or the reviewer's transcription. |
| AJ274 | `backend/app/models.py:43` | blank only for BLUE. |
| AJ275 | `backend/app/models.py:47` | where the change should appear (marked coordinates). |
| AJ276 | `backend/app/models.py:48` | mapped location in the updated PDF; empty when mapping failed. |
| AJ277 | `backend/app/models.py:50` | the machine verdict. |
| AJ278 | `backend/app/models.py:53` | used for GREEN/RED. |
| AJ279 | `backend/app/models.py:54` | used for YELLOW/BLUE. |
| AJ280 | `backend/app/models.py:55` | the rule or model that produced the verdict. |
| AJ281 | `backend/app/models.py:56` | raw numbers (offsets, scores, coordinates) kept for audit. |
| AJ282 | `backend/app/models.py:58` | reviewer typed text for BLUE (or misread) comments. |
| AJ283 | `backend/app/models.py:59` | reviewer edits to interpretation fields. |
| AJ284 | `backend/app/models.py:60` | reviewer override; the machine verdict is kept alongside. |
| AJ285 | `backend/app/models.py:64` | file names (inside the job's generated folder). |
| AJ286 | `backend/app/models.py:69` | A reviewer override always wins for display, but the machine verdict stays stored for audit. |
| AJ287 | `backend/app/models.py:79` | ignore computed keys such as final_status when loading back. |
| AJ288 | `backend/app/outputs/__init__.py:1` | Marks this folder as a Python package so its modules can be imported. |
| AJ289 | `backend/app/outputs/annotated_pdf.py:1` | This file writes the downloadable annotated COPY of the updated PDF: coloured transparent boxes, review-id labels, |
| AJ290 | `backend/app/outputs/annotated_pdf.py:2` | explanation notes and a four-colour legend. The uploaded original file is never opened for writing. |
| AJ291 | `backend/app/outputs/annotated_pdf.py:3` | PyMuPDF can add real PDF annotations (rectangles, notes) to a page. |
| AJ292 | `backend/app/outputs/annotated_pdf.py:12` | Finds the page corner with the least ink to hold the legend and "location not mapped" markers, so important |
| AJ293 | `backend/app/outputs/annotated_pdf.py:13` | drawing content is not covered. Returns (x, y, 'left'\|'right', 'top'\|'bottom'). |
| AJ294 | `backend/app/outputs/annotated_pdf.py:25` | Runs the real work in the isolated worker so a MuPDF crash cannot take the web server down. |
| AJ295 | `backend/app/outputs/annotated_pdf.py:30` | Opens a COPY of the updated pdf from the upload folder, draws on it, and saves under generated/<job>/. |
| AJ296 | `backend/app/outputs/annotated_pdf.py:40` | our coordinates are VISIBLE ones; PDF writing needs unrotated ones, so convert. |
| AJ297 | `backend/app/outputs/annotated_pdf.py:42` | legend block (also used as a margin list for unmapped requests) |
| AJ298 | `backend/app/outputs/annotated_pdf.py:50` | the pop-up note linked to each box |
| AJ299 | `backend/app/outputs/annotated_pdf.py:57` | transparent so the drawing underneath stays visible. |
| AJ300 | `backend/app/outputs/annotated_pdf.py:73` | Four coloured swatches with their full labels, then (if any) one line per request whose location could not be mapped. |
| AJ301 | `backend/app/outputs/reports.py:1` | This file writes the review report in three formats from the SAME table: Excel (pictures in cells), PDF (pictures in a |
| AJ302 | `backend/app/outputs/reports.py:2` | table) and CSV (text only, because a CSV file cannot hold pictures). Column order: serial no, marked snapshot, updated |
| AJ303 | `backend/app/outputs/reports.py:3` | snapshot, marked page number, then the other details. |
| AJ304 | `backend/app/outputs/reports.py:6` | openpyxl creates .xlsx files and can embed pictures into cells. |
| AJ305 | `backend/app/outputs/reports.py:10` | Pillow shrinks crops to a sensible size before they are embedded (keeps the file small and readable). |
| AJ306 | `backend/app/outputs/reports.py:15` | pale cell colours for each status. |
| AJ307 | `backend/app/outputs/reports.py:16` | (header, Excel width in characters). The first four columns are fixed by the client's request; images sit in columns 2-3. |
| AJ308 | `backend/app/outputs/reports.py:25` | zero-based positions of the two picture columns inside COLS. |
| AJ309 | `backend/app/outputs/reports.py:26` | embedded image box in pixels and the matching row height in points. |
| AJ310 | `backend/app/outputs/reports.py:37` | One table row. The two picture cells are None here; each writer puts the picture (or nothing, for CSV) there. |
| AJ311 | `backend/app/outputs/reports.py:46` | Scales an image to fit the cell box, keeping its proportions; returns a PNG in memory. |
| AJ312 | `backend/app/outputs/reports.py:104` | ONE plain .csv file. CSV cannot contain pictures, so the two snapshot columns are left out here; the Excel and PDF |
| AJ313 | `backend/app/outputs/reports.py:105` | reports carry them. Everything else keeps the same order, and Sr. No. matches the other two formats. |
| AJ314 | `backend/app/outputs/reports.py:114` | the BOM makes Excel open UTF-8 text correctly. |
| AJ315 | `backend/app/outputs/reports.py:119` | Runs in the isolated worker like every other PyMuPDF job, so an engine crash cannot take the web server down. |
| AJ316 | `backend/app/outputs/reports.py:125` | The crops are large PNGs; a 700x440 JPEG is sharp enough at the size shown in the PDF and keeps the file small. |
| AJ317 | `backend/app/outputs/reports.py:134` | Writes text into a box, shrinking the font until it fits; if even the smallest size overflows the text is cut with "...". |
| AJ318 | `backend/app/outputs/reports.py:147` | A3 landscape table, ~5 rows per page: Sr. No. \| marked snapshot \| updated snapshot \| page no. \| request \| comment \| findings. |
| AJ319 | `backend/tests/__init__.py:1` | Marks this folder as a Python package so its modules can be imported. |
| AJ320 | `backend/tests/conftest.py:1` | pytest configuration: puts the backend folder on the import path so tests can "import app...". |
| AJ321 | `backend/tests/helpers.py:1` | Test helpers: build small synthetic "marked" and "updated" PDFs with known content, and run the real pipeline on them. |
| AJ322 | `backend/tests/helpers.py:4` | PyMuPDF creates the synthetic drawings and annotations. |
| AJ323 | `backend/tests/helpers.py:10` | baseline point of the tag text that the client wants replaced (original text SF-206) |
| AJ324 | `backend/tests/helpers.py:11` | blank spot where the client wants a new tag |
| AJ325 | `backend/tests/helpers.py:12` | the single line the client crosses out with an X |
| AJ326 | `backend/tests/helpers.py:13` | a double line (ambiguous X target) |
| AJ327 | `backend/tests/helpers.py:17` | Draws the same base drawing every time (random lines use a fixed seed) with switches for the edits an update might make. |
| AJ328 | `backend/tests/helpers.py:32` | drawing number so page matching works |
| AJ329 | `backend/tests/helpers.py:37` | The base drawing plus one of each markup type the V1 rules must handle. |
| AJ330 | `backend/tests/helpers.py:60` | Same steps as the web API: validate + store, run the pipeline, return (job, requests). |
| AJ331 | `backend/tests/test_samples.py:1` | Tests on the two REAL supplied sample pairs. Nothing here hard-codes a result for a specific comment; the tests check |
| AJ332 | `backend/tests/test_samples.py:2` | structural guarantees (coverage, rule-consistency, outputs) that must hold for any input. |
| AJ333 | `backend/tests/test_samples.py:24` | no mark silently omitted |
| AJ334 | `backend/tests/test_samples.py:37` | GREEN/RED always carry evidence and a mapped location |
| AJ335 | `backend/tests/test_samples.py:39` | YELLOW means understood: interpretation present, reason given |
| AJ336 | `backend/tests/test_samples.py:41` | BLUE keeps the interpretation blank |
| AJ337 | `backend/tests/test_samples.py:51` | every box lies on the page |
| AJ338 | `backend/tests/test_synthetic.py:1` | Tests on small synthetic PDFs whose correct answers are known. They prove each of the four statuses can be produced |
| AJ339 | `backend/tests/test_synthetic.py:2` | for the right reason, and that GREEN needs evidence at the mapped location (not elsewhere on the page). |
| AJ340 | `backend/tests/test_synthetic.py:31` | identical to the original: nothing was done |
| AJ341 | `backend/tests/test_synthetic.py:83` | after transcription it is understood (YELLOW or better), never silently BLUE |
| AJ342 | `backend/tests/test_synthetic.py:90` | the web form always sends comment_text (empty for BLUE) together with the transcription; the transcription must win. |
| AJ343 | `backend/tests/test_synthetic.py:100` | MT-201 exists on the sheet, but not at the mapped location |
| AJ344 | `backend/tests/test_synthetic.py:127` | the box really sits on the replaced tag |
| AJ345 | `frontend/css/styles.css:1` | Styles for the whole page. The four status colours are CSS variables so the list, boxes and badges always agree. |
| AJ346 | `frontend/css/styles.css:6` | Top bar and progress indicator. |
| AJ347 | `frontend/css/styles.css:17` | Three-column workspace: list \| viewers \| detail. |
| AJ348 | `frontend/css/styles.css:38` | Viewers: both panes use the same transform (set from JavaScript) so zoom/pan stay synchronised. |
| AJ349 | `frontend/css/styles.css:54` | Detail panel sections. |
| AJ350 | `frontend/css/styles.css:66` | Narrow windows: stack list, viewers and detail vertically so nothing is squeezed. |
| AJ351 | `frontend/index.html:2` | The single web page. It holds the upload bar, the request list, two synchronised viewers and the detail panel; css/styles.css styles it and js/*.js makes it work. |
| AJ352 | `frontend/index.html:11` | Top bar: choose the two PDFs, start processing, see progress and any error message. |
| AJ353 | `frontend/index.html:31` | Left column: summary counts, search, status filters and the list of every review request. |
| AJ354 | `frontend/index.html:40` | Middle: the marked and updated drawings side by side; zoom and pan are shared. |
| AJ355 | `frontend/index.html:54` | Right column: everything about the selected request, plus the reviewer tools. |
| AJ356 | `frontend/js/api.js:1` | Thin wrapper around fetch() so every server call, and every readable error message, is handled in one place. |
| AJ357 | `frontend/js/api.js:7` | body was not JSON; keep the status text */ } |
| AJ358 | `frontend/js/app.js:1` | Main page logic: upload and progress, the request list with search/filter, the detail panel, and reviewer actions. |
| AJ359 | `frontend/js/app.js:6` | Text from PDFs is untrusted. Everything inserted with innerHTML goes through esc() so a comment can never inject HTML. |
| AJ360 | `frontend/js/app.js:41` | the report link follows the format chosen in the dropdown (xlsx, pdf or csv). |
| AJ361 | `frontend/js/app.js:55` | unticked = clean updated drawing with no result boxes. |
| AJ362 | `frontend/js/app.js:142` | Opening the page as /?job=<id> reloads an earlier job's results (jobs are kept in the database). |
| AJ363 | `frontend/js/viewer.js:1` | The synchronised viewer. One shared transform {s,x,y} drives both panes, so zoom and pan always stay together. |
| AJ364 | `frontend/js/viewer.js:2` | The page images are rendered at 1 px per PDF point, so a box in PDF points is simply positioned in CSS pixels. |
| AJ365 | `frontend/js/viewer.js:4` | offU shifts the updated pane when a mapped location differs from the marked one. |
| AJ366 | `frontend/js/viewer.js:11` | lets CSS keep labels and borders the same on-screen size at any zoom. |
| AJ367 | `frontend/js/viewer.js:27` | Zoom to ~1:1 and centre both panes on their own rectangles (the updated pane gets an offset if the spots differ). |
| AJ368 | `frontend/js/viewer.js:38` | items = [{rect, status, label, cls}] in PDF points. |
| AJ369 | `frontend/js/viewer.js:49` | Mouse wheel zooms around the cursor; dragging pans. |
| AJ370 | `launcher.py:1` | This file is how an installed Trace PDF starts and stops. "launcher.py" starts the local web server (hidden, no console window) |
| AJ371 | `launcher.py:2` | and opens the browser; "launcher.py stop" shuts the server down. The Start Menu shortcuts created by the installer call it. |
| AJ372 | `launcher.py:13` | an uncommon fixed port so it does not clash with other local tools (8000, 8080...); bookmarks keep working. |
| AJ373 | `launcher.py:20` | True when something already answers on our port (a second click on the shortcut then just opens the browser). |
| AJ374 | `launcher.py:29` | Waits up to 60 s for the server to come up, then opens the default browser on the tool. |
| AJ375 | `launcher.py:38` | Kills the server and its PDF worker (/T = whole process tree) using the pid saved at start-up. |
| AJ376 | `launcher.py:50` | The tool runs without a console (pythonw), so print/log output has nowhere to go; send it to a log file instead. |
| AJ377 | `launcher.py:58` | this guard is required: the PDF worker re-imports this file and must not start a second server. |
| AJ378 | `tools/number_aj.py:1` | Maintenance tool. It gives every "AJ#:" / "AJn:" comment in the project a unique, sequential number (in file order) and |
| AJ379 | `tools/number_aj.py:2` | regenerates the AJ index inside docs/CODE_GUIDE.md. Run it after adding or removing comments:  python tools
umber_aj.py |
| AJ380 | `tools/number_aj.py:7` | only source files carry AJ comments; docs and generated data are skipped. |
| AJ381 | `tools/number_aj.py:9` | matches both unnumbered placeholders (AJ#:) and already-numbered comments (AJ12:). |
| AJ382 | `tools/number_aj.py:14` | Stable order (sorted relative paths) so numbers only change when comments are added or removed. |
| AJ383 | `tools/number_aj.py:16` | hidden folders such as .venv (third-party code) are never touched. |
| AJ384 | `tools/number_aj.py:30` | a file's first AJ comment must be its purpose statement near the top. |
| AJ385 | `tools/run_samples.py:1` | Command-line runner: processes a marked/updated PDF pair WITHOUT the web server and writes the three downloads. |
| AJ386 | `tools/run_samples.py:2` | Usage:  python toolsun_samples.py "Markup 01.pdf" "Update 01.pdf"   (defaults to both supplied sample pairs) |
| AJ387 | `tools/run_samples.py:7` | lets this script import the backend package. |
| AJ388 | `tools/run_samples.py:17` | Same steps the API performs: validate+store, run the pipeline, then build the annotated PDF, XLSX and CSV ZIP. |
<!-- AJ-INDEX-END -->
