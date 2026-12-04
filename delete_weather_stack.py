#!/usr/bin/env python3
"""Remove the weather advisor stack: the Python replacement for delete_weather_stack.sh."""
import argparse
import logging

from stack.clients import AwsClients
from stack.weather import delete_weather_stack
from stack.weatherconfig import WeatherSettings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=".env", help="path to the settings file")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = WeatherSettings.from_file(args.env)
    delete_weather_stack(settings, AwsClients.create(settings.region))


if __name__ == "__main__":
    main()
