# Can our ETF panel predict ICI bond ETF issuance?

Research vintage December 12, 2026. The target is the first published ICI estimate of net issuance for US bond ETFs. The ICI combined series also includes mutual funds. The two populations can move in opposite directions. [ETF release](https://www.ici.org/research/stats/etf_flows) · [Combined release](https://www.ici.org/research/stats/combined_flows)

## Paired test

Both panels use the same reporting periods, database freeze dates and historical release information. Narrow coverage consists of eligible iShares and State Street funds. Expanded coverage includes all eligible core issuers. Observed flow sums split-adjusted changes in shares times end-of-observation NAV. The gap-adjusted forecast adds the median of prior matched differences between ICI and that panel. An additive gap also works when observed flows are negative or near zero. The benchmarks are the latest known ICI release and the arithmetic mean of available earlier matched ICI estimates.

| USD billions | Nov 24 replay | Dec 2 replay | Dec 9 forward test | Mean absolute error on 2 releases |
|---|---:|---:|---:|---:|
| Narrow observed | 5.39 | 3.77 | 2.51 | 5.21 |
| Expanded observed | 6.67 | 4.49 | 3.03 | 4.21 |
| Narrow gap-adjusted | 12.92 | 11.26 | 9.96 | 2.30 |
| Expanded gap-adjusted | 14.19 | 11.98 | 10.48 | 3.29 |
| ICI historical average | 10.34 | 10.52 | 10.20 | 1.73 |
| Last ICI release | 1.74 | 11.43 | 8.15 | 6.49 |
| ICI first release | 11.434 | 8.152 | Pending | |

The extra issuers contributed $1.276B and $0.719B on the two replay dates. Schwab provided $0.893B of the first addition and PIMCO provided $0.442B of the second. Coverage improved the raw measurement in both weeks. Both gap-adjusted models overshot both first releases. The broader model inherited a gap learned predominantly on a 51-fund panel. Over the two most recent expanded-panel weeks the median gap was $4.21B, which gives $7.24B for December 9. This is sensitivity to the coverage regime. It has no probability interpretation.

For December 3–9 the 64 contributors had $1,146.05B verified starting assets at the December 2 close (64/64), with inflow of 26.41 bp. SGOV supplied $2.125B of the $3.027B sample inflow. Seven of the 71 participating funds lacked a usable full-period chain and two included funds missed an intermediate session pair. The latter can capture a multi-session share change but use a single end NAV for that change. Schwab had no eligible contribution in this window.

## What to collect next

* Prioritize taxable bond ETF shares outstanding and NAV. For November 25–December 2 our taxable sample was +$5.439B versus ICI +$9.094B. Our municipal sample was -$0.946B versus ICI -$0.942B. Municipal coverage also matters. In the preceding period the municipal sample was +$0.074B versus ICI +$2.235B. The public series cannot attribute the residual to a specific missing ETF.
* Restore complete histories for participating issuers first. Then test daily sponsor or licensed shares and NAV for Vanguard BND, BNDX and VCIT. Rank other additions by unrepresented assets *within* taxable and municipal categories, frequency of missing observations and marginal forecast improvement. Test share-class definitions for shared portfolios, split adjustments and overlapping holdings. Compare the same release dates before and after every addition.
* At October month-end the 51 observed ETFs represented approximately $1.010T against ICI's $2.737T across 1,030 bond ETFs. A 36.9% asset share and a 5.0% fund-count share describe different dimensions of coverage. Flows can concentrate in a single issuer or product, so neither percentage provides a stable scaling factor. [ICI monthly ETF assets](https://www.ici.org/research/stats/etf/etfs-10-26)
* Preserve first-print ICI labels, every forecast and the eligible holdings at a fixed pre-release cutoff. Seek 52–104 weekly observations spanning inflows and outflows. Then compare the ICI-only mean, a fixed sponsor panel, the expanding universe and a taxable/municipal model weighted by verified starting assets. Use expanding chronological training windows, common holdouts, paired absolute-error reductions, bias, outflow-week direction and interval coverage. Report uncertainty in paired error differences using time blocks when history supports it.

## Evidence and limits

Only seven matched ICI targets were verified in this study. All seven were positive. On November 18 the sampled ETFs lost $4.836B while ICI reported a revised $1.848B inflow. Always predicting an inflow would have been right seven times. Two archived pre-release replays cannot establish directional skill, a reliable error bound, or a superior model. This research design was chosen retrospectively. December 9 is the first forecast frozen for subsequent scoring.

The November 28 and December 5 database backups predate their respective target publications. Each historical replay uses today's alignment code on observations and ICI releases available at the historical freeze. It trains only on earlier targets and keeps the original holiday close on Tuesday November 24. November 18 was known at $1.741B for the first two runs and is in the December 8 release at $1.848B. The five labels in the November 24 source are values as published on that date, which can include revisions to earlier observations. [November 24 ICI table](https://www.ici.org/node/57015/printable/pdf)

## Reproduction

The release ledger records verified official amounts in millions of USD and when they were observed in a publication. The JSON stores the frozen forecasts, eligible ETF contributions, starting assets, and training observations in USD. To score a new forward test, verify the first release against ICI and append its publication date and amount to the ledger. The dashboard rebuilds the score table from the frozen inputs. Later revisions must retain their own publication dates.

From repository root, install the project with its development dependencies. For each archived date, extract only the database member from the matching dated state asset where still retained. Update the label ledger from the official publication before generating a new forecast, and verify its period boundary. The CLI checks the database retrieval date and requires an adjacent, unpublished target in the supplied ledger. [Dated state assets](https://github.com/TJConnellyContingentMacro/bond_fund_flows/releases/tag/pipeline-state)

```sh
python scripts/nowcast_ici.py /path/to/2026-12-12.db 2026-12-12 2026-12-09
python scripts/build_dashboard.py
pytest -q
```

| Database vintage | Forecast period end | Database SHA-256 |
|---|---|---|
| 2026-11-28 | 2026-11-24 | b45e4743850105a872040f83b6da3d5630596f821e77a533ca9653a8cce7791f |
| 2026-12-05 | 2026-12-02 | de48668c8dabc9c119bb830a3317081776c08f2990af137307efc824525b2302 |
| 2026-12-12 | 2026-12-09 | 9aa512e5aeff6ac56e19527e94a4ce7d83e17f82394c18dc91f4f6ee6def6205 |
