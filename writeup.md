# Wealth Graph Case Study

## 1. Measuring the Form D coverage gap

SEC ETFS returned 33,493 Form D and D/A filings from the period June 3, 2025 to December 3, 2026. I did a 250 filing sample across 18 monthly windows using random seed 42, which resulted in 247 distinct issuers. 

After filtering organization like names, 151 filings, or 60.4%, contained at least one apparent individual. Note: this is only a name quality measures, it does not establish if the person is involved in the issuer or a beneficial owner.

| State or country of incorporation | Filings | Share |
| --- | ---: | ---: |
| Delaware | 177 | 70.8% |
| Cayman Islands | 26 | 10.4% |
| Luxembourg | 12 | 4.8% |
| All other locations | 35 | 14.0% |

| Form D entity type | Filings | Share |
| --- | ---: | ---: |
| Limited partnership | 126 | 50.4% |
| Limited liability company | 68 | 27.2% |
| Other | 33 | 13.2% |
| Corporation | 21 | 8.4% |
| Business trust | 2 | 0.8% |

The preliminary Form D screen identified 17 issuers, or 6.9%, with an operating company looking profile. It used entity type, investment statues, industry, and name. It is not a verified operation status determination though, the full sample results are in `data/coverage_report.md`.

## 2. Triangulating public sources

SEC submissions were joiend to the sample by CIK. The resulting records contain SIC codes, filing links, and websites submitted to the SEC.

For issuers in New York, I searched the Department of State registry by name prefix and only kept the ones with exact normalized legal name amtches. Registry matches confirmed that the entity was registered but did not reveal ownership. 

In the latest run, SEC submissions enrished all 247 users. The New York registry matched 10 of 62 candidates, and 5 of 7 website candidates passed the title check. The pipeline used no paid databases or login gated sources. Unfortunately matching remains a weak point because public issuer names are inconsistent filings and registries. 

## 3. Classification and manual review

I manually labeled 50 issuers using their Form D name, industry, exemptions, and entity type. The labels capture the four categories listed in the instructions:

- Fund or management company: pooled-investment and fund-management
- SPV or syndicate vehicle: series, feeder, Delaware Statutory Trust, and co-investment
- Shell or holding entity: holding-company
- Operating company: an issuer supported by operating-company evidence

Each label, reasoning, and supporting SEC URL are in `data/labeled_50.csv`.

| Category | Precision | Recall | F1 | Labeled support |
| --- | ---: | ---: | ---: | ---: |
| Operating company | 1.000 | 0.667 | 0.800 | 3 |
| Fund/management company | 0.969 | 1.000 | 0.984 | 31 |
| SPV/syndicate vehicle | 0.933 | 0.933 | 0.933 | 15 |
| Shell/holding entity | 1.000 | 1.000 | 1.000 | 1 |

The overall accruact was 96.0%. This is a curation check rather than an actual holdout test (the labels use many of the same fields as the rules). It should aslo be noted that in the shell/holding category there was support from only one issuer.

The complete details are in `data/classification_report.md`.

## 4. Scored records

`data/scored_30.csv` contains 30 named people associated with issuers classified as operating companies. Fundraising amounts are used only to rank the records. They are not estimates of personal wealth.

Each record marks wealth as not estimable and liquidity as unknown. The introductio strength is weak or unverified unless the collected evidence establishes a relationship. Every evidence group includes a source URL and retreival timestamp.

## 5. Limits and practical viability

Because of the time limit, I did not have enough time to parse linked ownership filings, look at complete company websites, or search professional networks. Two additional checks improved the source matching:

- Prefix-only NY registry searches returned unrelated entities, so normalized legal-name matches were required
- Several website candidates failed the title check and were therefore excluded

The manual labels share visible Form D cues with the classifier, making the reported accuract somewhat optimistic. 

Overall, I believe a limited wealth graph is possible. Public filings can identify some officers, fundraising events, and legal entities. A complete private wealth graph is hard to do from these sources alone. The Form D does not share personal ownership or net worth information.

Therefore I believe the output is useful for generating leads but not for claiming precise wealth.

**AI Use**: I mainly used AI to help me throughout the collection process (collect.py). Writing the code to search the SEC filing index for Forms D and D/A were tedious and relatievly simple so I trusted AI to do that portion. I then verified the output.