"""Thin CLI entry point. Real logic lives in hungryhungry.process_llm.run_batch()."""

from hungryhungry.process_llm import run_batch

if __name__ == "__main__":
    run_batch()
