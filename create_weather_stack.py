#!/usr/bin/env python3
"""Build the weather advisor stack: the Python replacement for create_weather_stack.sh."""
import argparse
import logging
import sys

from stack.clients import AwsClients
from stack.weather import PrerequisiteError, check_prerequisites, create_weather_stack
from stack.weatherconfig import WeatherSettings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=".env", help="path to the settings file")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = WeatherSettings.from_file(args.env)
    aws = AwsClients.create(settings.region)
    try:
        db_host = check_prerequisites(aws, settings)
    except PrerequisiteError as err:
        sys.exit(str(err))
    outputs = create_weather_stack(settings, aws, db_host)
    outputs.save()

    dns = outputs.alb_dns_name
    print()
    print(f"Done. ALB DNS name: {dns}")
    print(f"Weather service: http://{dns}:{settings.weather.listener_port}/weather?zip=60616 (saved lookups: /history)")
    print(f"Advisor page:    http://{dns}:{settings.advisor.listener_port}/")
    print("Give the target groups 2 to 3 minutes to report healthy (the first boot installs Node and your app).")


if __name__ == "__main__":
    main()
