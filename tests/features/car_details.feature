Feature: Car details
  For an electric car I want the battery, its state of health and whether
  it has a heat pump, tow hitch or 360° camera.

  Scenario: Battery, state of health and tri-state equipment flags
    Given car 340593 has a 69 kWh battery at 97 % health with equipment "trekhaak afneembaar, achteruitrijcamera"
    When I ask for the details of car "340593"
    Then the battery is 69 kWh with 97 % health
    And the flag "tow_hitch" is true because of "trekhaak afneembaar"
    And the flag "heat_pump" is unknown
    And the flag "camera_360" is unknown

  Scenario: A sold or removed car
    When I ask for the details of car "999"
    Then I get the error "not found"

  Scenario: An invalid id
    When I ask for the details of car "abc"
    Then I get the error "must be numeric"
