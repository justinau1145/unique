# Part 3: Manual-label evaluation

Precision and recall are measured against the 50 manually reviewed Form D labels in `labeled_50.csv`.
The labels were selected with random seed 42 and use many of the same visible Form D fields as the rules, so this is a check rather than an separate holdout set evaluation.

| Category | Precision | Recall | F1 | Support |
| --- | ---: | ---: | ---: | ---: |
| operating_company | 1.000 | 0.667 | 0.800 | 3 |
| fund_or_management_company | 0.969 | 1.000 | 0.984 | 31 |
| spv_or_syndicate_vehicle | 0.933 | 0.933 | 0.933 | 15 |
| shell_or_holding_entity | 1.000 | 1.000 | 1.000 | 1 |

Overall accuracy: 0.960 across 50 labeled issuers.
Note: The shell/holding estimate is based on one labeled issuer.

Error pattern: an issuer's Form D legal name and investment fund exemption can make an operating business or a single-deal vehicle look like a fund. Therefore public evidence collected here does  not reveal private company operations or ownership structure.
