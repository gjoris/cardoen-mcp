Feature: Showrooms
  Cardoen sells centrally; I pick a showroom for delivery and want the
  closest one first.

  Scenario: Showrooms sorted by distance from Berlaar
    Given Cardoen has the showrooms
      | name             | street                 | postal | city      | lat     | lon    |
      | Cardoen Brugge   | Pathoekeweg 96         | 8000   | Brugge    | 51.2190 | 3.2110 |
      | Cardoen Lier     | Mechelsesteenweg 254/1 | 2500   | Lier      | 51.1226 | 4.5454 |
      | Cardoen Geel     | Van-Doornelaan 7       | 2440   | Geel      | 51.1268 | 4.9391 |
    When I list the showrooms near 51.117, 4.659
    Then the showrooms are "Cardoen Lier, Cardoen Geel, Cardoen Brugge" in that order
    And "Cardoen Lier" is about 8 km away
