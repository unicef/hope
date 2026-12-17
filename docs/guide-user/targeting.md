---
title: Targeting
tags:
    - Planner
    - Programme Cycle
    - Payment
---
The Targeting module allows querying households based on programme criteria and defining entitled households to be included as recipients for a transfer. In this regard, HOPE can perform complex computation analysis resulting in composite vulnerability scores.

## Why is Targeting Important?
The Target Population Module both defines the beneficiary list and provides insight as to whether programme objectives are met. The Targeting module is used to create lists of eligible households matching the programme's criteria. The module can undertake complex queries on household and individual household members' information to define the lists of households to be included in each cash programme.

Once the list of households has been defined, it will be added to the selected programme and will be used to send cash transfers to the households. When conducting a registration of beneficiaries, the project team can choose to either collect detailed data only about the head of the household and one alternate collector, or to collect detailed data from all the members of the household. The decision to collect either detailed information on one member or all the members of the household will determine the type of targeting that can be done in the targeting module. Depending on the targeting methodology of the programme, either one of the options can be selected.

For more information on the Targeting module and the key functionalities of this module, click here.

## What Do I Need to Know When Creating a Target Population?

- To create a Target Population, first define the Programme for which the Target Population is created through the Programme Module
- Many Target Populations can be associated with a given Programme
- If the user selects a Programme which was configured to use Head of household (HoH) data only, the first filter is set as relationship to HoH and cannot be changed or removed
- For more in depth targeting (such as using a score calculated upon multiple vulnerabilities) custom formulas can created using “Steficon rules”, this can be requested through your HOPE CO focal point or a ticket via Service gateway.


## How to setup a target population

1. Select the targeting tab on the left menu and click on the ‘CREATE NEW’ button to create a new target population.
    ![Image](_screenshots/targeting/targ_12.png)

    !!! note

        Note: The information icon next to the ‘Create New’ button displays the fields that are available for targeting.

1. Enter the New Target Population. Set Targeting Criteria by selecting programme cycle, the payment plan and the target population name.
    ![Image](_screenshots/targeting/targ_13.png)

2. Click "Add Filter" to apply the relevant targeting criteria that will filter the households or individuals needed for your Programme. For example, if your Programme targeting is based on RDI, search for 'Registration Data Import' field and select the respective RDI then click save.

Click Payment Channel Validation, and select delivery mechanism. The FSP is taken from the payment plan.
    ![Image](_screenshots/targeting/targ_14.png)

!!! note

         Payment Channel Validation validates FSP and Delivery mechanism requirements for beneficiaries selected in the Target Population. This rule ensures that beneficiary data is compliant with FSPs data requirements for payments. This will allow early validation of the TP against payment requirements. Once the TP is built, the user is able to see individuals that failed requirements within TP results: “COLLECTORS FAILED PAYMENT CHANNEL VALIDATION” to make an informed decision on sending this TP for payment module.

1. Once you save the target population a summary of the selected households will be displayed. If the targeted population meets your Programme criteria, you can proceed to lock the target population in preparation to create the payment list. If the Programme criteria is not met you can edit the target population and select the relevant criteria.
    ![Image](_screenshots/targeting/targ_15.png)

    !!! note

        You have the option to exclude households with active adjudication tickets. Below the targeting criteria you can also exclude households or individuals using a list of households IDs or Individual IDs.

2. Once your done with targeting click on ‘MARK READY’ so that target population can be used to create a payment list.
    ![Image](_screenshots/targeting/targ_16.png)

## Targeting by IDs

In the **Add Filter** dialog you can list household IDs, and in programmes that allow individual filters also individual IDs. An individual ID targets that individual's whole household.

When you save a target population, on creation or after an edit, HOPE checks every ID entered in its filters. If some of them will not be targeted, a **Some IDs will not be targeted** dialog lists them before anything is saved:

| Line | Which IDs |
|---|---|
| Duplicate | An ID entered more than once, across all filters. Each extra copy counts once |
| Invalid | IDs that do not exist in this programme |
| Withdrawn | Household IDs of withdrawn households, and individual IDs of individuals who are withdrawn or whose household is withdrawn |
| Excluded | IDs whose household is listed in **Excluded Target Population Entries**, by its household ID or by the ID of any of its members |

Each line shows the count and the IDs. The last line gives the number of valid and active IDs that remain and, in brackets, the number of households they belong to. A household entered by its own ID and by a member's ID counts as two IDs and one household. The other filters in the same rule and the exclusion options of the target population still apply. **PROCEED** saves the target population without the IDs listed; **CANCEL** returns to the form and saves nothing. When every ID will be targeted, the target population saves without the dialog.

![The dialog after saving one valid household ID together with a repeated ID, an unknown ID, a withdrawn individual and a household excluded through one of its members](_screenshots/targeting/ids-not-targeted-dialog.png)

The ID of a withdrawn individual does not bring their household into the target population. The household can still be targeted by its household ID or by the ID of an active member.

## Custom target populations

In HOPE complex targetting requirements can be handled by the Steficon tool that allows for more in-depth targeting, such as using a score calculated upon multiple vulnerabilities. Country Offices can develop their own scoring (for example through a proxy means testing model) and engage with HQ support to develop the appropriate formula on HOPE. This score can be used as a second-tier criterion for inclusion or exclusion.
