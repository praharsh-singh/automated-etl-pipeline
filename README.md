# Clean and merge messy spreadsheets

Merges CSV, Excel and JSON files into one clean table, and gives you a record of everything that was changed, removed or left out, so you can check the work instead of trusting it. You describe your columns once, in a short settings file. After that, each run is one command.

![Seven messy rows and what the tool did with each](docs/before_after.png)

## What you get

One Excel workbook, `cleaned_data.xlsx`, with a sheet for each part ([sample](docs/sample_cleaned_data.xlsx)):

| Sheet | What is in it |
|---|---|
| Summary | One page: rows in and out, and problems by file and by column ([picture](docs/summary.png)) |
| Clean data | The finished table, with only your columns |
| Rejected | Rows that could not be used, in their original form, with the reason and the faulty cells marked |
| Review | Clean rows that deserve a look: possible repeats and unusual values |
| Changes | One line for every cell changed in the clean rows, every changed heading and every removed duplicate |
| Row sources | The file and row each clean row came from |

The same lists can also be saved as plain CSV files, for loading into other software. That happens by itself when there are more than 100,000 rows to list, and the workbook then holds only the summary. `etl_run.log` records what happened on each run.

Every input row ends up in exactly one place: clean, rejected or removed as a duplicate. The run stops if the numbers don't add up. Completely blank rows are skipped and not counted.

![The Rejected sheet, with the faulty cells marked](docs/rejected.png)

![The change log](docs/change_log.png)

## How it treats your data

- **It doesn't guess.** A blank or `UNKNOWN` in a required number column sends the row to the Rejected sheet. It never becomes 0. `$15.00` and 03/04/2024 are read only if the settings say which currency and which date order to expect.
- **It is careful with duplicates.** What counts as a duplicate depends on your data, so there are two ways to run it:
  - **Several rows can share a number**, such as one order with three items. All the items are kept. A row that is repeated in another file or sheet is removed. A row that is repeated inside the same file is kept and listed for review, because it may be real.
  - **Every row has its own ID**, such as a payment reference. You name that column in the settings. Identical rows are then removed. Rows with the same ID but different values are all rejected, because the tool can't know which is right.
- **It checks columns before merging.** Extra spaces, letter case and column order don't matter, and you can list other names for a column, such as `Qty` for `Quantity`. If a column is missing or unexpected, the run stops and names the file.
- **It saves everything or nothing.** If a run fails, the results of the previous run are left as they were.

## Tested on real data

The sample files in this repo are synthetic, with known errors. The tool was also run on [Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii), a public dataset of real sales from a UK online retailer: one Excel workbook with two sheets.

| | |
|---|---|
| Rows read | 1,067,371 |
| Rows found in both sheets, extra copy removed | 22,523 |
| Repeats inside a sheet, kept and listed for review | 11,812 |
| Cells with stray spaces fixed | 208,683 |
| Rows rejected | 0 |
| Clean rows | 1,044,848 |
| Time and memory, reading Excel and saving the clean rows as a separate Excel file | 93 seconds, 1.6 GB (Apple silicon Mac, Python 3.14) |

Both sheets contain the same sales for 1 to 9 December 2010. Merged without this check, those rows would have added £377,488.45 to the total a second time.

This also shows what "clean" doesn't mean. The clean rows still include 5 bad-debt entries with negative prices and thousands of rows priced at 0. They are valid numbers, so the tool keeps them. The rules below, such as `min`, list them for review.

The counts were worked out a second time without the tool's code, and the Excel output was compared cell by cell with an earlier CSV run. The dataset itself is not in this repo.

## File types

| Type | Endings | Notes |
|---|---|---|
| Text | `.csv` `.tsv` `.txt` | Values separated by a comma, semicolon, tab or vertical bar, found automatically. UTF-8 or UTF-16. |
| Excel | `.xlsx` `.xlsm` `.xls` | Every sheet is read. IDs shown as `00123` keep their zeros. |
| JSON | `.json` `.jsonl` `.ndjson` | A list of flat records. |

You can mix types in one folder.

## Run it

You need Python 3.12 or newer. The commands are for macOS and Linux.

```
git clone https://github.com/praharsh-singh/automated-etl-pipeline.git
cd automated-etl-pipeline
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python etl_data_cleaner.py
```

This cleans the two sample files in `raw_corporate_reports/`. You should see 100 rows read, 14 duplicates removed, 17 rejected and 69 clean. Open `cleaned_data.xlsx` to see the result. The sample settings also save the CSV files.

The exit code is 0 when the run finished, 1 when it stopped without writing results, and 2 when it finished but left a file out (only if you allow that in the settings).

## Use your own files

Make a folder for the job with your files in it and a settings file called `pipeline.yaml`:

```yaml
input_folder: client_files
workbook: results/clean_orders.xlsx

columns:
  Order ID: {type: text, required: yes, also_called: [Order No]}
  Customer: {type: text}
  Date:     {type: date, order: day first}
  Item:     {type: text, required: yes}
  Quantity: {type: whole number, required: yes, also_called: [Qty], min: 1}
  Price:    {type: decimal number, required: yes, currency: "$", min: 0}
```

Check it first, then run it:

```
.venv/bin/python etl_data_cleaner.py check examples/shop_orders/pipeline.yaml
.venv/bin/python etl_data_cleaner.py run examples/shop_orders/pipeline.yaml
```

`check` writes nothing. It says what the job will do, points out mistakes in the settings by line number, and tests your files against the columns. The example above is in `examples/shop_orders`, so you can try it: 13 rows read, 1 duplicate removed, 2 rejected, 10 clean and 2 of those listed for review.

| Setting | What it does |
|---|---|
| `input_folder` | Where your files are. This and all other paths start from the folder of the settings file. |
| `columns` | The columns in the result, in order. Types: `text`, `whole number`, `decimal number`, `date`. |
| `required` | `yes` rejects rows without this value. Otherwise a blank stays blank. |
| `also_called` | Other headings that mean this column. Put a heading with `#` or `:` in quotes. |
| `workbook` | The result. Other files go next to it. |
| `row_id` | The column that gives every row its own ID, if there is one. See the warning below. |
| `row_id_conflicts` | `reject` (default) or `review`: what to do with rows that share an ID but differ. |
| `repeats_in_one_file` | `review` (default) or `remove`: only used without a `row_id`. |
| `skip_bad_files` | `yes` leaves out files with problems and says so. Otherwise the run stops. |
| `separate_files` | `yes` also saves the lists as plain files. `file_names` changes their names. |
| `log` | Where to keep the record of each run. |

Rules for one column, all optional:

| Rule | Example | What it does |
|---|---|---|
| `currency` | `"$"` or `[Rs, INR]` | Removes this sign from numbers. A number with any other sign is rejected, not converted. |
| `written_as` | `"1,234.56"` | How numbers with separators are written. Also `"1,23,456.78"`, `"1.234,56"` and `"1 234,56"`. |
| `order` | `day first` | How to read dates like 03/04/2024: `day first` or `month first`. Without it they are rejected. |
| `same_as` | `{United Kingdom: [UK, GB]}` | Writes several spellings as one, ignoring capitals and extra spaces. |
| `letter_case` | `upper` | Writes text in `upper` or `lower` case. |
| `min`, `max` | `0`, `2024-12-31` | The usual range of a number or date. |
| `allowed` | `[S, M, L]` | The usual values of a text. |
| `pattern` | `"[A-Z]{2}[0-9]+"` | What a text usually looks like, as a regular expression. |
| `if_unusual` | `reject` | What to do with values that break `min`, `max`, `allowed` or `pattern`. The default is `review`: the row is kept and listed, because it may be real, like a refund. |

**Don't use an order or invoice number as `row_id` if it can cover several items:** the items of one order would be rejected as conflicts. The run prints a warning when rows are rejected for this reason.

## Use the results

1. **Start with the Summary sheet** to see how many rows were read, removed, rejected and kept.
2. **Fix what is on the Rejected sheet.** Each row names the file and row it came from. Correct the value in that original file and run again. Don't put the results in the input folder. If the reason says "valid copy kept", a good version of the row is already in the clean data.
3. **Decide on the Review sheet.** These rows are already in the clean data. If a repeat is real, do nothing. If it is a mistake, delete it from the original file and run again.
4. **Look something up on the Changes sheet** when you want to know why a value or row is different. There is nothing to do there.

## Limits

- It checks that values are present, readable and within the rules you set. It can't know whether they are correct.
- Dates need a four-digit year, and month names must be in English. Time zones are not read.
- Currencies are never converted. If Excel shows a sign through cell formatting, the tool sees only the number, so it can't notice a different currency there.
- All files must have the same columns, under the same or listed names, with headers in the first row.
- Text files in other encodings, nested JSON, and Excel formulas saved without results stop the run with a message.
- In merged Excel cells, only the first cell has the value; the others read as blank.
- All data is held in memory. One million rows used about 1.6 GB.
- Excel holds 1,048,576 rows per sheet. A larger result stops the run; use CSV instead.
- If you open a CSV result in Excel, Excel itself may drop leading zeros. The workbook keeps them.
- The Row sources sheet matches the Clean data sheet by row number, so sorting the clean data breaks the match.
- A power cut at the moment the files are being replaced could leave a mix of old and new files.
- PDF, XML and Google Sheets are not read directly.
- It has been tested on macOS and Linux, not on Windows.

## Tests

```
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

The tests use sample data with known errors, so the expected counts are exact. They also replay the change log on random messy files to confirm that it accounts for every difference, and make saving fail at each step to confirm that earlier results survive.

An audit of the first version found three serious faults: duplicates were kept, unreadable numbers became 0, and a stray space in a header split a column in two. Each has a test in `tests/test_critical_findings.py` that fails on that version and passes now.

## How the code is organised

| File | Job |
|---|---|
| `etl_cleaner/cli.py` | The `run` and `check` commands |
| `etl_cleaner/config.py` | Reads the settings file and explains mistakes in it |
| `etl_cleaner/settings.py` | What a job needs to know |
| `etl_cleaner/readers.py` | Reads each file type as text |
| `etl_cleaner/extract.py` | Checks columns and merges files |
| `etl_cleaner/transform.py` | Trims spaces and applies the rules of each column |
| `etl_cleaner/values.py` | Reads written numbers and dates |
| `etl_cleaner/validate.py` | Finds duplicates and splits clean from rejected |
| `etl_cleaner/changes.py` | Builds the change log |
| `etl_cleaner/report.py` | Builds the summary page |
| `etl_cleaner/workbook.py` | Builds the workbook |
| `etl_cleaner/load.py` | Saves all files, or none |
| `etl_cleaner/pipeline.py` | Runs the steps in order |
| `get_data.py` | Makes the sample files again |

## Licence and credit

The code is under the [MIT licence](LICENSE).

Dataset used for testing: Chen, D. (2012). Online Retail II [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CG6D. Licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
