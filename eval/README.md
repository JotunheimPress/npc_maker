# Comparing characters before and after a change

`characters.py` makes the same characters with two versions of npc_maker, everything but the name and role left to
the AI, and puts them side by side.

```bash
git worktree add /tmp/npc-old origin/master
.venv/bin/python eval/characters.py --repo /tmp/npc-old --out eval/results/old.jsonl --runs 2
.venv/bin/python eval/characters.py --repo .            --out eval/results/new.jsonl --runs 2
.venv/bin/python eval/characters.py --compare eval/results/old.jsonl eval/results/new.jsonl > eval/results/page.md
```

It uses the model that is loaded (`KOBOLD_URL`, default `http://localhost:5001`) for about 100 seconds a character, so
run it when nobody is playing. If the model stops answering, it stops too and keeps what it has. Nothing is saved in
npc_maker.

- `characters.json` holds the characters, each with a few facts and the book each fact is from. A fact is a pattern:
  `right` found means it was said, `wrong` found means it was contradicted, neither means it wasn't said. A pattern can
  misread a sentence, so read the texts below the counts.
- `--extra my.json` adds characters kept outside this public repository. `--only "Corwin,Fiona"` picks some.
- Both sides use the same seeds. Two runs are a hint, not a proof.
- `eval/results/` is ignored by git.
