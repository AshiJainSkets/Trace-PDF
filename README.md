# Skets Trace PDF (V2)

Skets Trace PDF is a native Windows desktop application (PySide6 / Qt) for drawing review. One window holds four tools under a shared ribbon whose tabs never change: Home (the start page, Tool guide and shortcuts), Review & Takeoff, Overlay Pages, Markup Comparison and View. Each tool's commands live in its own ribbon panel; Open, Select, Undo/Redo and Zoom sit in the quick-access bar at the top:

- **Review & Takeoff:** markups (text, callouts, clouds, shapes, highlights, stamps, AEC symbols), drawing scales and calibration, quantity takeoff (length, polylength, area, perimeter, volume, count, Dynamic Fill), a Markups list with status, replies and Excel export, a Tool Chest, text search with OCR, Batch Link, Batch Slip Sheet, PDF export with annotations, and collaboration through markup packages, XFDF and a shared folder.
- **Overlay Pages:** earlier revision in red, revised in blue, with automatic and manual alignment.
- **Markup Comparison:** checks client markups against an updated PDF and exports the verified results.

See [the V2 engineering handoff](HandOff%20File/Trace%20PDF%20V2%20Handoff.md) for architecture, file map, tests and limits.

## Install and open

Run `Installer\Output\Skets Trace PDF Setup 2.0.0.exe` (per user, no admin rights; it updates an installed 1.0.0 in place and keeps its saved work). Open Skets Trace PDF from the Start Menu, double-click its desktop icon, or right-click a PDF and choose **Open with › Skets Trace PDF**. Everything is stored on this computer.

## Run from source

```powershell
.\.venv\Scripts\python.exe -m desktop
.\.venv\Scripts\python.exe -m desktop "C:\path\plan.pdf"
```

## Review and measure

All commands below are on the **Review & Takeoff** ribbon panel.

1. **Scale:** **Set scale** (`1/4" = 1'-0"`, `1:100`, …) or **Calibrate** (click both ends of a known dimension). **Region** gives a viewport its own scale.
2. **Measure:** Length, Polylength, Area, Perimeter, Volume (depth on the ribbon), Count, or **Dynamic Fill** (click inside a room). Enter, double-click or right-click finishes. Hold **Shift** for 0/45/90°; the green marker snaps to ends, midpoints and intersections.
3. **Mark up:** use the Markup tab, or the **Tool Chest** panel for stamps, symbols and standard comments (click, then click the drawing, or drag it on).
4. **Review:** set subject, status, comment and replies in **Properties**; sort, filter, total and export everything in the **Markups list**.
5. **Batch:** **Batch Link** links sheet references; **Slip Sheet** swaps in revised sheets (from one or more PDFs) and carries markups over; **OCR all pages** makes scans searchable; **Export PDF** writes a copy with real annotations and links.
6. **Collaborate:** export or import a markup package, exchange XFDF with Bluebeam or Acrobat, or choose a shared network folder and turn on **Live sync** to merge everyone's markups automatically.
7. **Page labels:** Batch › **Page Labels** (or right-click a thumbnail). Press **Select**, drag a box around the sheet number, then another around the title; the name becomes `{OCR1} - {OCR2}`. Press **Read all pages**, fix any cell, then **Apply**. Exported PDFs carry the labels.
8. **Sheet index:** Batch › Sheet index lists sheet number, title and revision per page; Export PDF turns them into bookmarks.

View › Panels (Ctrl+1 / Ctrl+2 / Ctrl+3) hides or shows the left, right and bottom panels.

Press F1 for keyboard shortcuts; Home › Tool guide explains every feature step by step.

## Compare two revisions

1. Open **Overlay Pages** and upload an earlier PDF and a revised PDF.
2. Verify the selected sheets. Unique drawing numbers match independently of page order. Use Previous sheet, Next sheet or the dropdowns to move between pairs or choose different sheets. The workspace lists unmatched page numbers.
3. Check red earlier linework, blue revised linework and dark overlap. Toggle layers or adjust opacity for inspection.
4. Zoom in to load finer detail for the visible area. If the drawings are offset, use automatic alignment when available or adjust the revised layer by dragging or entering offsets, rotation and scale. Use **Fit** to bring both sheets into view.

## Review markup results

Drawing box colours indicate the action. Red is Delete / Deleted, yellow is Modify / Modified, and green is Add / Added. The marked pane shows the requested action. The updated pane assigns a change colour only when the machine verifies the change. Gray boxes flag unverified or other requests. Review badges, filters and report status retain the separate verification verdict.

Trace PDF checks leader endpoints for supported vector tags and PDF callouts. If a tag moves, a match at the original target can still verify the change. Ambiguous and unverifiable leaders stay in Needs human review. Open the request to see what was requested, found, and used to decide. Recompare the PDFs to refresh older verdicts, or rerun an individual item.

## Test and build

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
powershell -ExecutionPolicy Bypass -File .\Installer\Build-Installer.ps1 -Version 2.0.0
```

The installer requires Inno Setup 6 and a populated Python 3.12 x64 virtual environment to build. It produces `Installer/Output/Skets Trace PDF Setup 2.0.0.exe` and bundles its runtime. Uninstall removes the app directory and any jobs stored inside it.

The test suite writes job data. Use a disposable source copy to preserve existing storage. The baseline handoff records intermittent Windows native exceptions observed in full-suite runs.
