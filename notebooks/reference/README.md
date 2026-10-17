# Reference workflows

These notebooks preserve the earlier preparation and model-specific
inference workflows, including their saved outputs. They are research references;
the numbered notebooks one directory above provide the current reproducible
workflow.

| Notebook | Original role |
| --- | --- |
| [Bench_Alliance_GTdata_step1_0412.ipynb](Bench_Alliance_GTdata_step1_0412.ipynb) | Link BioC papers to Alliance annotations and construct paper selections |
| [Bench_Alliance_FactExtract_GPTmodels_step2_0412.ipynb](Bench_Alliance_FactExtract_GPTmodels_step2_0412.ipynb) | GPT targeted/open extraction through the OpenAI client |
| [Bench_Alliance_FactExtract_ClaudeModels_step2_0416.ipynb](Bench_Alliance_FactExtract_ClaudeModels_step2_0416.ipynb) | Claude targeted/open extraction through the `claude` CLI |

Two machine-specific absolute paths were replaced with repository-relative
paths: the preparation notebook's paper directory and the GPT notebook's final
exploratory CSV-export directory. Other code and saved outputs remain research
records. Several cells still assume a root-level raw-data layout, and the final
GPT export cell references an external `json_parsing` helper. Check those cells
before reusing them. Compatibility links cover the old prepared/output
directories, but not the original root-level raw-data layout. These reference
notebooks are not plug-and-play after the reorganization; use the numbered
notebooks for new runs.

GPT reads `OPENAI_API_KEY` from the environment; the example export is a
placeholder. Claude requires its separately installed and authenticated CLI.
Inference cells can process the entire selection and contact external providers
when executed. Historical cost estimates and recorded outputs describe the
original experiments. They are not results of the new numbered notebooks.
