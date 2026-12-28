Feature: Make names are resolved against Cardoen's sitemap
  Cardoen's brand pages use their own slugs, so the server matches what I
  type against the brands listed in sitemap-search.xml.

  Background:
    Given the sitemap lists the brands "mercedes-benz, volkswagen, volvo"

  Scenario: A common short name is mapped to the official slug
    Given Cardoen lists 2 electric cars of make "Volkswagen" on its brand page
    When I search for make "VW" with fuel "electric"
    Then the search used only the listing "https://www.cardoen.be/en/search-car/volkswagen/offers/electric/"
    And I get 2 cars

  Scenario: An unknown make returns suggestions and fetches no listing
    When I search for make "volvp"
    Then I get 0 cars
    And the note suggests "volvo"
    And no listing page was requested

  Scenario: A make without stock for the fuel falls back to the fuel listing
    Given Cardoen has no "electric" listing for "mercedes-benz"
    And Cardoen lists these electric cars
      | id | make  | model | price | year | km   | availability |
      | 1  | Volvo | EX30  | 31999 | 2024 | 1000 | available    |
    When I search for make "Mercedes" with fuel "electric"
    Then I get 0 cars
    And the note says "searched the electric listing instead"
