Feature: Resilience and respect for robots.txt

  Scenario: Listing pages fall back to JSON-LD when the Nuxt data is gone
    Given the electric listing only has JSON-LD for car 340593 at 31999 euro
    When I search for "electric" cars from 18000 to 35000 euro
    Then I get 1 cars
    And the response is marked degraded

  Scenario: Stock that changes while paging is detected
    Given page 1 of the electric listing says 30 cars and page 2 says 29 cars every time
    When I search for "electric" cars
    Then the scan is not consistent
    And the note says "Stock changed while paging"

  Scenario: Filter URLs that robots.txt disallows are never requested
    Then fetching "https://www.cardoen.be/en/search-car/?fuelTypes%5B%5D=electric" is refused
    And fetching "https://www.cardoen.be/en/search-car/?mileage%5Bmax%5D=1" is refused
    And fetching "https://example.com/" is refused
