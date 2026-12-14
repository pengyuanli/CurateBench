# Reference workflows

These notebooks document the earlier preparation and model-specific inference
workflows. They include selected historical outputs. The archived Claude
session was interrupted, so its progress log represents a partial run.
Use the [numbered notebooks](../README.md) for new experiments.

| Notebook | Original role |
| --- | --- |
| [Bench_Alliance_GTdata_step1_0412.ipynb](Bench_Alliance_GTdata_step1_0412.ipynb) | Link BioC papers to Alliance annotations and construct paper selections |
| [Bench_Alliance_FactExtract_GPTmodels_step2_0412.ipynb](Bench_Alliance_FactExtract_GPTmodels_step2_0412.ipynb) | GPT targeted/open extraction through the OpenAI client |
| [Bench_Alliance_FactExtract_ClaudeModels_step2_0416.ipynb](Bench_Alliance_FactExtract_ClaudeModels_step2_0416.ipynb) | Claude targeted/open extraction through the `claude` CLI |

Several cells assume the original root-level raw-data layout, and the final
GPT export cell references an external `json_parsing` helper. These paths
and dependencies belong to the earlier experiments. Use the
[numbered notebooks](../README.md) with the current [data layout](../../data/README.md)
for new experiments.

GPT reads `OPENAI_API_KEY` from the environment. Claude requires its separately
installed and authenticated CLI.
Inference cells can process the entire selection and contact external providers
when executed. Historical cost estimates and recorded outputs describe the
original experiments. They are not results of the new numbered notebooks.
