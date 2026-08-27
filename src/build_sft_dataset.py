"""Build leakage-resistant chat SFT data from CurateBench ground truth."""
import argparse, hashlib, json, random
from pathlib import Path

CATS = ("bp", "cc", "mf", "expression", "disease")
SYSTEM = "You are a biomedical curator. Return ontology-aligned C. elegans gene facts as valid JSON."

def split_for(pmid, seed):
    value = int(hashlib.sha256(f"{seed}:{pmid}".encode()).hexdigest()[:8], 16) % 100
    return "train" if value < 80 else "validation" if value < 90 else "test"

def build_example(pmid, record, max_chars):
    text = "\n\n".join(f"[{x.get('section_type','UNKNOWN')}]\n{x.get('text','')}" for x in record.get("paper_text", []))
    facts = []
    for category in CATS:
        for item in record.get(category, []):
            if item.get("annotation"):
                facts.append({"category": category, "statement": item["annotation"]})
    if not text or not facts:
        return None
    user = "Extract the curated C. elegans gene facts supported by this paper. Return a JSON array.\n\nPaper:\n" + text[:max_chars]
    return {"pmid": str(pmid), "messages": [{"role":"system","content":SYSTEM},{"role":"user","content":user},{"role":"assistant","content":json.dumps(facts, ensure_ascii=False)}]}

def main():
    p=argparse.ArgumentParser(); p.add_argument("--ground-truth", required=True); p.add_argument("--output-dir", default="artifacts/sft"); p.add_argument("--seed",type=int,default=42); p.add_argument("--max-paper-chars",type=int,default=60000); a=p.parse_args()
    data=json.load(open(a.ground_truth)); out=Path(a.output_dir); out.mkdir(parents=True,exist_ok=True)
    buckets={x:[] for x in ("train","validation","test")}
    for filename,record in sorted(data.items()):
        pmid=filename.removesuffix(".json"); example=build_example(pmid,record,a.max_paper_chars)
        if example: buckets[split_for(pmid,a.seed)].append(example)
    for split,rows in buckets.items():
        random.Random(a.seed).shuffle(rows)
        with open(out/f"{split}.jsonl","w") as f:
            for row in rows: f.write(json.dumps(row,ensure_ascii=False)+"\n")
    # MLX-LM names the validation file valid.jsonl.
    with open(out/"valid.jsonl", "w") as f:
        for row in buckets["validation"]: f.write(json.dumps(row,ensure_ascii=False)+"\n")
    manifest={"seed":a.seed,"split_unit":"PMID","counts":{k:len(v) for k,v in buckets.items()},"source":a.ground_truth}
    json.dump(manifest,open(out/"manifest.json","w"),indent=2); print(json.dumps(manifest,indent=2))
if __name__ == "__main__": main()
