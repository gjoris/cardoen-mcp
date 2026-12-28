Feature: Searching the Cardoen stock
  As a buyer I want to search Cardoen's used cars with my own filters,
  while the server only uses listing URLs that robots.txt allows.

  Background:
    Given Cardoen lists these electric cars
      | id | make    | model    | price | year | km     | availability |
      | 1  | Volvo   | EX30     | 31999 | 2024 | 27618  | available    |
      | 2  | Hyundai | Ioniq 5  | 30499 | 2025 | 28137  | available    |
      | 3  | Tesla   | Model 3  | 28999 | 2023 | 106568 | available    |
      | 4  | Fiat    | E-500    | 14499 | 2022 | 30000  | available    |
      | 5  | Renault | E-R5     | 24999 | 2026 | 7127   | sold         |
      | 6  | MG      | MG4      | 21999 | 2024 | 20355  | reserved     |

  Scenario: Electric cars between 18 and 35 thousand euro from 2023 onward
    When I search for "electric" cars from 18000 to 35000 euro built in 2023 or later
    Then I get the cars 3, 2, 1 in that order
    And the search used only the listing "https://www.cardoen.be/en/search-car/electric/"

  Scenario: Sold and reserved cars are hidden unless asked for
    When I search for "electric" cars including sold and reserved ones
    Then the result contains the cars 4, 6, 5, 3, 2, 1

  Scenario: Sorting by mileage and by newest registration
    When I search for "electric" cars sorted by "km"
    Then I get the cars 1, 2, 4, 3 in that order
    When I search for "electric" cars sorted by "year_desc"
    Then I get the cars 2, 1, 3, 4 in that order

  Scenario: Mileage limit
    When I search for "electric" cars with at most 28000 km
    Then I get the cars 1 in that order
