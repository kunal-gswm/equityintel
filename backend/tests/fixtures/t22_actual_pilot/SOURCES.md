# T22 Actual Pilot Validation Fixtures

These `30` files are verbatim copies of the actual acquired pilot artifacts used for T22 end-to-end validation (`tests/test_t22_pilot_validation.py`). Checksums for every artifact are pinned in `SHA256SUMS.txt`.

## Source & Redistribution Terms

1. **SEC EDGAR Form 6-K Filings** (`infy_indas_fy25_exv99w03.htm`, `infy_div_2024_05_31.htm`, `infy_div_2024_10_29.htm`, `infy_div_2025_05_30.htm`, `infy_div_2025_10_27.htm`):
   - Source: US SEC EDGAR (`https://www.sec.gov/Archives/edgar/data/1067491/...`).
   - Redistribution: Public regulatory filings; unrestricted redistribution permitted.
2. **Government of India Press Information Bureau (PIB) Releases** (`ireda_pib_fy24.html`, `ireda_pib_fy25.html`):
   - Source: PIB (`https://www.pib.gov.in/...`, `PRID=2018321` and `PRID=2121943`).
   - Redistribution: Official Government of India public press releases; redistribution permitted with attribution.
3. **TejHQ Indian Markets Dataset** (`tejhq_nse_IREDA_*`, `tejhq_nse_INFY_*`, `tejhq_actions_INFY_*`):
   - Source: `tejhq/indian-markets` (`tejhq/tej-bazaar`) via Hugging Face `datasets-server.huggingface.co/filter`.
   - License: **MIT License** (`tejhq/tej-bazaar`, secondary aggregation derived from official NSE Bhavcopies and corporate-action circulars); redistribution permitted with attribution.
