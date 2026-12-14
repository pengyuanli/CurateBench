# Import papers from this folder

Copy files here, then open **More → Sync local files** in the workbench.
Check the import summary for accepted papers, duplicates and errors.

| File | Contents |
|---|---|
| `<PMID>.txt` | Plain text with the title on the first nonempty line. Use the numeric paper ID as the filename. |
| `.json` | One prepared paper or BioC document containing a PMID. |
| `.jsonl` | One prepared paper per line, each with a PMID. |

Use UTF-8. For A1 and A2, include `target_genes` in a prepared record.
The workbench saves a local copy and leaves the source file in place. Review
the paper before starting a model from **More → Run a model**.

Use **More → Import paper or review** for a colleague’s exported review package.
See the [workbench guide](../../docs/WORKBENCH.md) for model outputs and scoring.
