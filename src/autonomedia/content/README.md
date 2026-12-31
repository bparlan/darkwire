# `content/`

What text a platform receives.

- `drafts.py`: `ensure_draft`: reuse the stored draft or write one
  (brand tokens, optional AI rewrite, render, mention guard).
- `render.py`: deterministic per-platform rendering (no clock, RNG or network).
- `brands.py`: resolve `{{brand:key}}` tokens to an official handle or hashtag.
- `mentions.py`: only Brand Ledger accounts are ever tagged.
- `checks.py`: mechanical checks before review (link, length, ending, freshness).
- `audiences.py`: who reads each platform: suggestions, and what rewrites use now.
- `endings.py`: texts that stop in mid-sentence, by plain rules.
- `brand_usage.py`: which brands an idea uses.
- `generate.py`: write missing drafts across the backlog.
