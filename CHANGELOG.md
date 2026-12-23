# Changelog

## [26.12.1] - 2026-12-23

The first release: Tuya and Smart Life devices in Home Assistant, controlled
on the local network.

- **One login, no developer account.** The user code and a QR code in the
  Smart Life app give each device's local key and data points. After that
  the devices are controlled directly, on protocol 3.1 to 3.5.
- **Any device can be skipped.** Every device of the account is listed with a
  box to tick, also the ones that are switched off. A skipped device is
  remembered, is not offered as new again, and can be added later.
- **Search again under Configure.** Finds new devices and new addresses, and
  fetches new keys after a device was paired again.
- **Entities from the device's own data points.** Lights, thermostats,
  switches, numbers, selects, sensors and binary sensors. A data point the
  account does not describe becomes a sensor that starts disabled.
- **Found again by itself.** A device that was off or changed address is
  connected when it is heard on the network.
- Tuya's icon in Home Assistant. Texts in English and Swedish.
