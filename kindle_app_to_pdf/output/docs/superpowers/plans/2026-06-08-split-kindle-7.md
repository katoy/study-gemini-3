# Split Kindle_7 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Update `split_pdf.py` to split `Kindle_7.pdf` into 10 chapters and execute the split.

**Architecture:** Update the existing Python script's configuration dictionary and input file path, then run it in the terminal.

**Tech Stack:** Python 3, `pypdf` library.

---

### Task 1: Update `split_pdf.py`

**Files:**
- Modify: `split_pdf.py`

- [ ] **Step 1: Update the `input_pdf` and `chapters` dictionary in `split_pdf.py`**

```python
<<<<
    input_pdf = "./Kindle_6.pdf"
    output_directory = "./chapters"

    split_pdf(input_pdf, output_directory, chapters)
====
    input_pdf = "./Kindle_7.pdf"
    output_directory = "./chapters"

    split_pdf(input_pdf, output_directory, chapters)
>>>>
```

```python
<<<<
    chapters = {
        "ch_1": (1, 50),
        "ch_2": (51, 70),
        "ch_3": (71, 92),
        "ch_4": (93, 138),
        "ch_5": (139, 184),
        "ch_6": (185, 224),
        "ch_7": (225, 252),
        "ch_8": (253, 273),
    }
====
    chapters = {
        "ch_00": (1, 10),
        "ch_01": (11, 40),
        "ch_02": (41, 66),
        "ch_03": (67, 92),
        "ch_04": (93, 116),
        "ch_05": (117, 146),
        "ch_06": (147, 170),
        "ch_07": (171, 204),
        "ch_08": (205, 214),
        "ch_09": (215, 226),
    }
>>>>
```

- [ ] **Step 2: Commit configuration change**

```bash
git add split_pdf.py
git commit -m "chore: update split_pdf.py configuration for Kindle_7"
```

### Task 2: Execute Split

- [ ] **Step 1: Run the splitting script**

Run: `python3 split_pdf.py`
Expected: Output showing 10 chapters created successfully.

### Task 3: Verification

- [ ] **Step 1: Verify files in `chapters/` directory**

Run: `ls -l chapters/`
Expected: 10 files named `ch_00.pdf` through `ch_09.pdf`.
