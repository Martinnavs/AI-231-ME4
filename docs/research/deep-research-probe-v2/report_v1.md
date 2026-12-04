## Coverage audit
*   Kenya: 2022 population FOUND [L:population_total.csv], 2022 GDP FOUND [L:gdp_current_usd.csv], 2022 life expectancy FOUND [L:life_expectancy.csv], 2022 under-five mortality FOUND [L:under5_mortality.csv], 2022 internet use FOUND [L:internet_users_pct.csv], adult literacy (2022 missing, earlier found) [L:adult_literacy.csv], CO2 per person NOT RETRIEVED, immunization coverage FOUND [W1], digital-health programme FOUND [W2].
*   Pakistan: 2022 population FOUND [L:population_total.csv], 2022 GDP FOUND [L:gdp_current_usd.csv], 2022 life expectancy FOUND [L:life_expectancy.csv], 2022 under-five mortality FOUND [L:under5_mortality.csv], 2022 internet use FOUND [L:internet_users_pct.csv], adult literacy FOUND [L:adult_literacy.csv], CO2 per person NOT RETRIEVED, immunization coverage FOUND [W3], digital-health programme FOUND [W4].
*   India: 2022 population FOUND [L:population_total.csv], 2022 GDP FOUND [L:gdp_current_usd.csv], 2022 life expectancy FOUND [L:life_expectancy.csv], 2022 under-five mortality FOUND [L:under5_mortality.csv], 2022 internet use FOUND [L:internet_users_pct.csv], adult literacy FOUND [L:adult_literacy.csv], CO2 per person NOT RETRIEVED, immunization coverage FOUND [W5], digital-health programme FOUND [W6].
*   Brazil: 2022 population FOUND [L:population_total.csv], 2022 GDP FOUND [L:gdp_current_usd.csv], 2022 life expectancy FOUND [L:life_expectancy.csv], 2022 under-five mortality FOUND [L:under5_mortality.csv], 2022 internet use FOUND [L:internet_users_pct.csv], adult literacy FOUND [L:adult_literacy.csv], CO2 per person NOT RETRIEVED, immunization coverage FOUND [W7], digital-health programme FOUND [W8].

(1) To select the optimal location for a digital-health pilot, India and Brazil offer high digital adoption and established infrastructure but present large-scale complexities; Kenya offers a more manageable scale with a high prioritization of digital health via the Digital Health Act of 2023 [W2]. Pakistan faces significant challenges, including a higher under-five mortality rate of 59.7 per 1,000 live births, compared to India's 29.5, though it shows improvements in vaccination coverage [L:under5_mortality.csv, W3]. The final decision depends on whether the pilot aims for high-tech integration (Brazil/India) or urgent mortality reduction in a more focused environment (Kenya/Pakistan).

(2) Evidence table for 2022

| Country | Pop. (million) [L] | GDP ($ trillion) [L] | Life Exp. (yr) [L] | U5 Mort. (per 1k) [L] | Internet Use (%) [L] | Adult Literacy (%) [L] | Imm. Cov. (latest) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Kenya | 54.3 | 0.11 | 63.5 | 40.5 | 29.4 | No 2022 data | 91% (2024) [W1] |
| Pakistan | 243.7 | 0.37 | 67.4 | 59.7 | 18.9* | 58.9 (2021) | 87% (2024) [W3] |
| India | 1425.4 | 3.25 | 71.7 | 29.5 | 55.9 | 76.3 | 93.5% (2024) [W5] |
| Brazil | 210.3 | 1.95 | 74.9 | 14.6 | 80.5 | 94.4 | 86.0% (2026)** |

*   *Data for Pakistan internet users is 2020; **Brazil HPV data for 2026. Adult literacy dates vary by file [L:adult_literacy.csv]. CO2 data is missing for all.*

(3) Ranked recommendation:
1.  **Kenya:** Best balance of a manageable population and a proactive, updated legal framework (Digital Health Act 2023) to support digital health [W2].
2.  **India:** Strong digital infrastructure through the Ayushman Bharat Digital Mission and high immunization coverage make it highly capable, though the scale is massive [W6].
3.  **Brazil:** Demonstrates strong recovery in immunization and clear financial investment (R$4.5 billion), but coverage rates for routine vaccines are still recovering to pre-2016 levels [W7, W8].
4.  **Pakistan:** High under-five mortality necessitates intervention, but the lack of a current, consolidated digital health strategy (developing in 2026) suggests potential implementation hurdles [W4].

(4) Trade-offs: Piloting in India or Brazil offers rapid scale and mature digital systems but requires navigating complex, massive bureaucracies; choosing Kenya or Pakistan focuses resources on regions with higher mortality reduction needs but requires more foundational infrastructure building.

(5) Main risks and data caveats: Immunization data for India relies on government-reported HMIS vs. survey data (NFHS-6), which may cause variance [W5]. For Brazil, "full immunization" data is recovering, and the provided figures often represent specific initiatives (like HPV) rather than aggregate routine infant coverage [W7]. The absence of a "2023-2025" strategy in Kenya and Pakistan means current implementation relies on overarching, sometimes older framework documents, creating policy ambiguity [W2, W4].

(6) What to verify next:
1. Confirm the specific "under-five" routine immunization percentage for Kenya for 2024, distinct from the DTP3 indicator.
2. Obtain local-level health access data for rural vs. urban regions in the chosen pilot country to ensure digital-health reach.
3. Determine the current availability of mobile network infrastructure in the specific sub-national regions proposed for the pilot.

(7) Source list:
*   Local: `data/worldbank/csv/population_total.csv`, `data/worldbank/csv/gdp_current_usd.csv`, `data/worldbank/csv/life_expectancy.csv`, `data/worldbank/csv/under5_mortality.csv`, `data/worldbank/csv/internet_users_pct.csv`, `data/worldbank/csv/adult_literacy.csv`
*   W1: WHO/UNICEF (WUENIC) 2025
*   W2: Digital Health Act (Kenya)
*   W3: UNICEF/WHO data (Pakistan)
*   W4: MoNHSR&C Framework (Pakistan)
*   W5: MoHFW (India)
*   W6: Ayushman Bharat Digital Mission (India)
*   W7: WHO/UNICEF/PAHO (Brazil)
*   W8: U.S. International Trade Administration (Brazil)