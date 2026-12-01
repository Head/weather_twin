# Energy Weather Twin for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/release/Head/weather_twin.svg)](https://github.com/Head/weather_twin/releases)
[![License](https://img.shields.io/github/license/Head/weather_twin.svg)](LICENSE)

**Energy Weather Twin** is a custom integration for Home Assistant that [kurze Beschreibung einfügen, z. B.: correlates your energy consumption/solar production with local weather data and provides a custom dashboard panel].

## Features

* **Custom Sidebar Panel:** Dedicated frontend view for analyzing energy and weather data.
* **Historical Data Analysis:** Uses Home Assistant's `recorder` component to evaluate past trends.
* **UI Configuration:** Easy setup directly via the Home Assistant user interface (Config Flow).
* **[Weiteres Feature einfügen]:** [Kurze Beschreibung]

---

## Installation

### Option 1: Via HACS (Recommended)

1. Open **HACS** in your Home Assistant instance.
2. Click the three dots in the top right corner and select **Custom repositories**.
3. Add the URL `https://github.com/Head/weather_twin` and select **Integration** as the category.
4. Click **Add**, search for **Energy Weather Twin**, and click **Download**.
5. Restart Home Assistant.

### Option 2: Manual Installation

1. Download the latest release from the [Releases page](https://github.com/Head/weather_twin/releases) (or download the repository as a ZIP).
2. Extract the archive and copy the `custom_components/weather_twin` folder into your Home Assistant `config/custom_components/` directory.
3. Restart Home Assistant.

---

## Configuration

1. Go to **Settings** -> **Devices & Services** in Home Assistant.
2. Click **+ Add Integration** in the bottom right corner.
3. Search for **Energy Weather Twin** and follow the on-screen instructions.

---

## Troubleshooting & Issues

If you encounter any bugs or have feature requests, please open an issue on the [GitHub Issue Tracker](https://github.com/Head/weather_twin/issues).