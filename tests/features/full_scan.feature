Feature: Polite full-stock scans
  The site asks for 10 seconds between requests, so scanning the whole stock
  takes minutes. The server warns first and only scans when asked.

  Scenario: Without make or fuel I get an estimate instead of a slow scan
    When I search without make or fuel
    Then I get 0 cars
    And the response estimates about 350 seconds
    And no listing page was requested

  Scenario: With explicit permission the whole stock is scanned
    Given the whole stock has 30 cars over 2 pages
    When I search without make or fuel, allowing a full scan
    Then I get 30 cars
    And the scan is complete and consistent

  Scenario: A make listing with more pages than max_pages is reported as incomplete
    Given the sitemap lists the brands "volvo"
    And the Volvo listing has 50 cars over 3 pages
    When I search for make "volvo" reading at most 2 pages
    Then the scan is incomplete
    And the note says "Only 2 of 3 page(s) scanned"
