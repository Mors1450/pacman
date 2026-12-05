#!/usr/bin/env python3
"""Fine-tune an open model on YOUR PacMan usage (LoRA), so the weights become yours.   *** UNTESTED - needs an NVIDIA GPU ***

Steps:
  1. pacman-ai model export --out ~/pacman-train.jsonl          (needs a few hundred examples; more is better)
  2. pip install --user torch transformers peft datasets accelerate bitsandbytes     (a CUDA GPU with 12 GB+ VRAM for an 8B model in 4-bit)
  3. python3 finetune_lora.py --base meta-llama/Llama-3.1-8B-Instruct --data ~/pacman-train.jsonl --out ~/pacman-lora
     (use the Hugging Face model that matches your Ollama base; Llama needs you to accept its licence on huggingface.co first)
  4. Convert the adapter to GGUF with llama.cpp:   python3 convert_lora_to_gguf.py ~/pacman-lora --outfile ~/pacman-lora.gguf
  5. pacman-ai model build --adapter ~/pacman-lora.gguf

Only the assistant's own turns (the tool calls and answers) are trained on; system prompts, user messages and tool results are masked.
Libraries change often - if a call below fails, the error message will say which argument moved; the structure stays the same.
"""
import argparse
import json
import random


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--max-len", type=int, default=6144)
    ap.add_argument("--lr", type=float, default=1e-4)
    a = ap.parse_args()

    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    tok = AutoTokenizer.from_pretrained(a.base)
    model = AutoModelForCausalLM.from_pretrained(
        a.base, device_map="auto",
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_quant_type="nf4"))
    model = prepare_model_for_kbit_training(model)
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))

    def encode(messages):
        """Tokenise a whole conversation; labels are -100 everywhere except assistant turns."""
        ids, labels = [], []
        for i, m in enumerate(messages):
            prefix = tok.apply_chat_template(messages[:i], tokenize=False, add_generation_prompt=False) if i else ""
            upto = tok.apply_chat_template(messages[:i + 1], tokenize=False, add_generation_prompt=False)
            piece = tok(upto[len(prefix):], add_special_tokens=False)["input_ids"]
            ids += piece
            labels += piece if m["role"] == "assistant" else [-100] * len(piece)
        return ids[:a.max_len], labels[:a.max_len]

    examples = [encode(json.loads(l)["messages"]) for l in open(a.data, encoding="utf-8") if l.strip()]
    print(f"{len(examples)} training examples")
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=a.lr)
    model.train()
    for epoch in range(a.epochs):
        random.shuffle(examples)
        total = 0.0
        for step, (ids, labels) in enumerate(examples, 1):
            x = torch.tensor([ids], device=model.device)
            y = torch.tensor([labels], device=model.device)
            loss = model(input_ids=x, labels=y).loss
            (loss / 8).backward()                      # gradient accumulation of 8 examples
            total += loss.item()
            if step % 8 == 0:
                opt.step()
                opt.zero_grad()
            if step % 20 == 0:
                print(f"epoch {epoch + 1} step {step}/{len(examples)} loss {total / step:.4f}")
    model.save_pretrained(a.out)
    print(f"adapter saved to {a.out} - now convert it to GGUF (see the steps at the top of this file)")


if __name__ == "__main__":
    main()
