# Weather sources test
3947 range high-temperature bets, day-ahead forecasts. Veto = skip a bet when any listed model says the bracket is at least as likely as its price.

| models used to veto | bets kept | profit per $1 kept | total profit (1 contract each) | bets vetoed | vetoed bets' profit per $1 |
|---|---|---|---|---|---|
| none (no veto) | 3947 | +0.75% | $+27 | 0 | - |
| gfs_seamless | 1981 | -0.13% | $-2 | 1966 | +1.63% |
| ecmwf_ifs025 | 2190 | +0.75% | $+15 | 1757 | +0.74% |
| gfs_seamless, ecmwf_ifs025 | 1478 | +0.13% | $+2 | 2469 | +1.11% |
| gem_seamless | 1589 | +0.70% | $+10 | 2358 | +0.78% |
| gfs_seamless, ecmwf_ifs025, gem_seamless | 634 | -0.34% | $-2 | 3313 | +0.95% |
| gfs_hrrr | 1822 | +0.21% | $+4 | 2125 | +1.20% |
| gfs_seamless, ecmwf_ifs025, gfs_hrrr | 962 | -0.09% | $-1 | 2985 | +1.01% |
| icon_seamless | 1405 | +1.85% | $+24 | 2542 | +0.13% |
| gfs_seamless, ecmwf_ifs025, icon_seamless | 655 | +1.71% | $+10 | 3292 | +0.55% |
| ncep_hrrr_conus | 1839 | +0.48% | $+8 | 2108 | +0.98% |
| gfs_seamless, ecmwf_ifs025, ncep_hrrr_conus | 908 | -0.11% | $-1 | 3039 | +1.00% |
| ncep_nbm_conus | 1652 | -0.48% | $-7 | 2295 | +1.63% |
| gfs_seamless, ecmwf_ifs025, ncep_nbm_conus | 698 | -1.12% | $-7 | 3249 | +1.15% |
| ecmwf_ifs025, gem_seamless, gfs_hrrr, gfs_seamless, icon_seamless, ncep_hrrr_conus, ncep_nbm_conus | 227 | +2.10% | $+4 | 3720 | +0.66% |

Same with a wider forecast error (sigma 3.5F):

| models | kept | profit per $1 | total | vetoed | vetoed profit per $1 |
|---|---|---|---|---|---|
| gfs_seamless | 1722 | -0.33% | $-5 | 2225 | +1.58% |
| ecmwf_ifs025 | 1866 | +0.72% | $+12 | 2081 | +0.77% |
| gfs_seamless, ecmwf_ifs025 | 1233 | +0.46% | $+5 | 2714 | +0.88% |
| gem_seamless | 1192 | -0.09% | $-1 | 2755 | +1.11% |
| gfs_seamless, ecmwf_ifs025, gem_seamless | 379 | -0.88% | $-3 | 3568 | +0.92% |
| gfs_hrrr | 1525 | +0.01% | $+0 | 2422 | +1.21% |
| gfs_seamless, ecmwf_ifs025, gfs_hrrr | 646 | +0.40% | $+2 | 3301 | +0.81% |
| icon_seamless | 960 | +1.31% | $+12 | 2987 | +0.56% |
| gfs_seamless, ecmwf_ifs025, icon_seamless | 388 | +2.00% | $+7 | 3559 | +0.61% |
| ncep_hrrr_conus | 1550 | +0.51% | $+7 | 2397 | +0.89% |
| gfs_seamless, ecmwf_ifs025, ncep_hrrr_conus | 601 | +0.33% | $+2 | 3346 | +0.82% |
| ncep_nbm_conus | 1199 | +0.29% | $+3 | 2748 | +0.94% |
| gfs_seamless, ecmwf_ifs025, ncep_nbm_conus | 347 | -1.89% | $-6 | 3600 | +1.00% |
| ecmwf_ifs025, gem_seamless, gfs_hrrr, gfs_seamless, icon_seamless, ncep_hrrr_conus, ncep_nbm_conus | 87 | -0.05% | $-0 | 3860 | +0.76% |
