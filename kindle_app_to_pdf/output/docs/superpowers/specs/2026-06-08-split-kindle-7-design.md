# Design Doc: Kindle_7.pdf Chapter Splitting

- Date: 2026-06-08
- Topic: split-kindle-7

## Goal
Split the source PDF `Kindle_7.pdf` into 10 separate chapter files based on specific page ranges.

## Context
- Source File: `./Kindle_7.pdf` (approx. 269MB)
- Output Directory: `./chapters/`
- Tool: Existing `split_pdf.py` script (uses `pypdf`)

## Configuration
The following chapter mapping will be applied:

| Chapter | Start Page | End Page |
|---------|------------|----------|
| ch_00   | 1          | 10       |
| ch_01   | 11         | 40       |
| ch_02   | 41         | 66       |
| ch_03   | 67         | 92       |
| ch_04   | 93         | 116      |
| ch_05   | 117        | 146      |
| ch_06   | 147        | 170      |
| ch_07   | 171        | 204      |
| ch_08   | 205        | 214      |
| ch_09   | 215        | 226      |

## Implementation Details
1. Update `split_pdf.py`:
   - Set `input_pdf = "./Kindle_7.pdf"`
   - Update `chapters` dictionary with the mapping above.
2. Execute `python3 split_pdf.py`.
3. Verify that 10 PDF files are created in the `chapters/` directory.

## Success Criteria
- 10 PDF files created: `ch_00.pdf` through `ch_09.pdf`.
- Each file contains the correct page range from `Kindle_7.pdf`.
