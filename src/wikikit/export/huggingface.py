"""Put the book's dataset (`wikikit.export.download`) on HuggingFace.

    uv run --with huggingface_hub python -m wikikit.export.huggingface            say what would go
    uv run --with huggingface_hub python -m wikikit.export.huggingface --apply    send it

The whole `download/` folder goes: the data, the manifest, the schema, the
licence, and README.md, which is the dataset card.  The place is the book's
`dataset_repo`.  Needs a WRITE token once: `huggingface-cli login`, or HF_TOKEN.
Sending again adds a revision.
"""
import sys

from wikikit.corpora import current_corpus


def main(apply: bool) -> None:
    corpus = current_corpus()
    repo, folder = corpus.need("dataset_repo"), corpus.derived("download")
    if not (folder / "README.md").is_file():
        sys.exit(f"No dataset at {folder}: build it first (wikikit.export.download)")
    print(f"https://huggingface.co/datasets/{repo}")
    for f in sorted(p for p in folder.rglob("*") if p.is_file()):
        print(f"  {f.relative_to(folder).as_posix():24}{f.stat().st_size / 1e6:9.2f} MB")
    if not apply:
        print("  nothing sent (--apply sends it)")
        return
    from huggingface_hub import HfApi
    api = HfApi()
    api.create_repo(repo, repo_type="dataset", exist_ok=True)
    api.upload_folder(repo_id=repo, repo_type="dataset", folder_path=str(folder),
                      commit_message=f"{corpus.need("title")}: text and cross-references")
    print("  sent")


if __name__ == "__main__":
    main("--apply" in sys.argv[1:])
