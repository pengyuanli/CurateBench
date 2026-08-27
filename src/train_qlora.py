"""QLoRA SFT entry point for Qwen/Granite CurateBench experiments."""
import argparse, json
from pathlib import Path
import torch, yaml
from datasets import load_dataset
from peft import LoraConfig
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from trl import SFTConfig, SFTTrainer

def main():
    p=argparse.ArgumentParser(); p.add_argument("--config",required=True); a=p.parse_args(); cfg=yaml.safe_load(open(a.config))
    tokenizer=AutoTokenizer.from_pretrained(cfg["model_name_or_path"])
    quant=BitsAndBytesConfig(load_in_4bit=cfg["load_in_4bit"],bnb_4bit_quant_type="nf4",bnb_4bit_compute_dtype=torch.bfloat16,bnb_4bit_use_double_quant=True)
    model=AutoModelForCausalLM.from_pretrained(cfg["model_name_or_path"],quantization_config=quant,device_map="auto",torch_dtype=torch.bfloat16)
    files={s:str(Path(cfg["dataset_dir"])/f"{s}.jsonl") for s in ("train","validation")}
    dataset=load_dataset("json",data_files=files)
    def format_row(row): return tokenizer.apply_chat_template(row["messages"],tokenize=False,add_generation_prompt=False)
    lora=LoraConfig(r=cfg["lora_r"],lora_alpha=cfg["lora_alpha"],lora_dropout=cfg["lora_dropout"],target_modules=cfg["lora_target_modules"],task_type="CAUSAL_LM")
    args=SFTConfig(output_dir=cfg["output_dir"],max_length=cfg["max_seq_length"],learning_rate=cfg["learning_rate"],num_train_epochs=cfg["num_train_epochs"],per_device_train_batch_size=cfg["per_device_train_batch_size"],per_device_eval_batch_size=cfg["per_device_eval_batch_size"],gradient_accumulation_steps=cfg["gradient_accumulation_steps"],warmup_ratio=cfg["warmup_ratio"],logging_steps=cfg["logging_steps"],eval_steps=cfg["eval_steps"],save_steps=cfg["save_steps"],eval_strategy="steps",save_strategy="steps",bf16=cfg["bf16"],gradient_checkpointing=True,report_to="none",seed=cfg["seed"])
    trainer=SFTTrainer(model=model,args=args,train_dataset=dataset["train"],eval_dataset=dataset["validation"],peft_config=lora,formatting_func=format_row)
    result=trainer.train(); trainer.save_model(); tokenizer.save_pretrained(cfg["output_dir"])
    metrics={**result.metrics,**trainer.evaluate(),"experiment_name":cfg["experiment_name"],"model":cfg["model_name_or_path"]}
    json.dump(metrics,open(Path(cfg["output_dir"])/"metrics.json","w"),indent=2); print(metrics)
if __name__ == "__main__": main()

