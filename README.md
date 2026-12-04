## Adding individuals and delegates from XLSX (one-time scripts)

From time to time someone asks to add individuals directly using the Django shell. The scripts on this branch
provide that functionality and might be reused in the future:

- `src/hope/one_time_scripts/bulk_add_individuals.py` - adds individuals to existing households.
- `src/hope/one_time_scripts/bulk_add_delegates.py` - adds delegates (ALTERNATE collectors with no household,
  relationship NON_BENEFICIARY) in people programmes. It was created for files very similar to
  `development_tools/delegates_dummy.xlsx` in terms of structure.

Usage is described in each script's docstring. Always run with `apply=False` (validation only) first.

### Master badges
![ci status](https://github.com/unicef/hope/actions/workflows/ci.yml/badge.svg?branch=master)
[![codecov](https://codecov.io/gh/unicef/hope/branch/master/graph/badge.svg?token=ETHR78G5AM)](https://codecov.io/gh/unicef/hope)
### Develop badges
![ci status](https://github.com/unicef/hope/actions/workflows/ci.yml/badge.svg?branch=develop)
[![codecov](https://codecov.io/gh/unicef/hope/graph/badge.svg?token=ETHR78G5AM)](https://codecov.io/gh/unicef/hope)
# UNICEF Humanitarian cash Operations and Programme Ecosystem (HOPE)



[previously known as Humanitarian Cash Transfer (HCT) Management Information System (MIS)]

[![DPG Badge](https://img.shields.io/badge/Verified-DPG-3333AB?logo=data:image/svg%2bxml;base64,PHN2ZyB3aWR0aD0iMzEiIGhlaWdodD0iMzMiIHZpZXdCb3g9IjAgMCAzMSAzMyIgZmlsbD0ibm9uZSIgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIj4KPHBhdGggZD0iTTE0LjIwMDggMjEuMzY3OEwxMC4xNzM2IDE4LjAxMjRMMTEuNTIxOSAxNi40MDAzTDEzLjk5MjggMTguNDU5TDE5LjYyNjkgMTIuMjExMUwyMS4xOTA5IDEzLjYxNkwxNC4yMDA4IDIxLjM2NzhaTTI0LjYyNDEgOS4zNTEyN0wyNC44MDcxIDMuMDcyOTdMMTguODgxIDUuMTg2NjJMMTUuMzMxNCAtMi4zMzA4MmUtMDVMMTEuNzgyMSA1LjE4NjYyTDUuODU2MDEgMy4wNzI5N0w2LjAzOTA2IDkuMzUxMjdMMCAxMS4xMTc3TDMuODQ1MjEgMTYuMDg5NUwwIDIxLjA2MTJMNi4wMzkwNiAyMi44Mjc3TDUuODU2MDEgMjkuMTA2TDExLjc4MjEgMjYuOTkyM0wxNS4zMzE0IDMyLjE3OUwxOC44ODEgMjYuOTkyM0wyNC44MDcxIDI5LjEwNkwyNC42MjQxIDIyLjgyNzdMMzAuNjYzMSAyMS4wNjEyTDI2LjgxNzYgMTYuMDg5NUwzMC42NjMxIDExLjExNzdMMjQuNjI0MSA5LjM1MTI3WiIgZmlsbD0id2hpdGUiLz4KPC9zdmc+Cg==)](https://digitalpublicgoods.net/r/hope-humanitarian-cash-operations-and-programme-ecosystem)

## Documentation
#### [Click here to see the complete documentation](https://unicef.github.io/hope-documentation/)

## Overview

HOPE is UNICEF's humanitarian cash transfer corporate platform that is used since 2021 in more than 20 countries by UNICEF and its partners (Civil Society and Government organizations). HOPE provides a unified consolidated reporting for beneficiary data, increase accountability and traceability, grow cash programs while ensuring due diligence, risk informed implementation and overall - simplifying a system of complex processes to pay cash transfer at scale in humanitarian contexts.

**Summary:** The HOPE system allows organization disbursing cash transfers to perform the following function with programme quality assurance, data protection standards and a risk informed cash transfer delivery for Humanitarian Cash Transfers as well as incentive payments for frontline workers. HOPE offers the following high level functiinalities:
1.	Collect beneficiary data.
2.	Associate data with cash transfers programmes
3.	Create target populations.
4.	Manage payment lists.
5.	Send payment lists to Financial Service Providers (FSPs).
6.	Reconcile payments.
7.	Triangulate payment verification information directly from beneficiaries.
8.	Handle grievances and feedback.
9.	Provide reporting on key programme metrics.


HOPE is a digital product under the ownership of UNICE Programme Group Social Policy Social Protection. HOPE software libraries are release open source (https://github.com/unicef/hct-mis) the vision for HOPE is to become a Digital Public Good.

 <img width="451" alt="Picture1" src="https://github.com/unicef/hct-mis/assets/131235609/d9836361-0ba7-4acf-b37a-016081df750f">

Figure 1.1 The HOPE ecosystem
HOPE enhances the quality of programmes implementing Humanitarian Cash Transfers (HCT) by increasing compliance with UNICEF guidance and tools and ensuring accountability and traceability of the information managed. KoBoToolbox was chosen for its widespread use in the humanitarian community as the main mobile digital data collection tool to be integrated with HOPE. HOPE guides users in processing the required data for each step of the programme cycle in a standardised manner to ensure programme quality and prevent implementation bottlenecks.
Following the Principles for Digital Development, the “reuse and improve” and “collaborative” concepts, HOPE integrates existing solutions used by the humanitarian community and contributes to their improvement, aiming at further developing these solutions as a public good. Use of RapidPro as an integrated monitoring solution in HOPE allows the system to engage in real time communication with beneficiaries and match their responses with their assistance records to verify that payments were received.

### Why

|#| HOPE Functions  | Added Value |
|---|--------------------------|----------------------------------------------|
|1|Registration of payees data	| Quality Assurance for data collection, verification of eligibility |
|2|Deduplication of personal records|Mitigate the risk of duplicate records|
|3|Target payments|Ensure inclusion of relevant payees in payment plan|
|4|Entitlment Calculations|Ensure cash benefit entitlement rules are uphold|
|5|Payment Management|Approval, Authorization and Financial Release tracking|
|6|Reconciliation of Individual payment|Support liquidation or advance or reimbursement to Financial Service Provider|
|7|Payment Verification|Mitigate the risk of inaccurate FSP reports and fraud|
|8|Grievances Redressals and Payees Communications|Ensure payment quality and direct communication with payees|
|9|Roles base access|Uphold segragation of duties and data protection principles|
|10|Reporting|Access process and output indicators|

## Legal
Humanitarian cash Operations and Programme Ecosystem
Copyright (c) 2014 - 2024 UNICEF

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program.  If not, see <http://www.gnu.org/licenses/>.
