"""Write strings.json and translations/{en,sv}.json from the texts below."""

import json
import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "tuya_local_easyconf"


def texts(lang):
    sv = lang == "sv"
    user = {
        "title": "Logga in med Smart Life" if sv else "Log in with Smart Life",
        "description": (
            "Ange användarkoden från Smart Life-appen (Jag, kugghjulet, Konto och säkerhet, Användarkod). "
            "Kontot används bara för att hämta enheternas lokala nycklar och vilka datapunkter de har. "
            "Sedan styrs allt direkt på det lokala nätet."
            if sv
            else "Enter the user code from the Smart Life app (Me, the cog, Account and Security, User Code). "
            "The account is only used to fetch the devices' local keys and data points. "
            "After that everything is controlled directly on the local network."
        ),
        "data": {"user_code": "Användarkod" if sv else "User code"},
    }
    scan = {
        "title": "Skanna QR-koden" if sv else "Scan the QR code",
        "description": (
            "Skanna koden med Smart Life-appen (plustecknet, Skanna) och godkänn inloggningen. Tryck sedan Skicka. "
            "Därefter söker integrationen på nätet i några sekunder."
            if sv
            else "Scan the code with the Smart Life app (the plus sign, Scan) and approve the login. Then select Submit. "
            "The integration then searches the network for a few seconds."
        ),
    }
    devices_cfg = {
        "title": "Välj enheter" if sv else "Choose devices",
        "description": (
            "Kontot har {total} enheter, och {heard} av dem hörs på nätet just nu. Kryssa i dem som ska läggas till. "
            "En enhet du lämnar tom hoppas över och kommer ihåg, och du kan lägga till den senare under Konfigurera. "
            "En ikryssad enhet som inte hörs ansluts så snart den dyker upp.\n\nPå nätet men inte i kontot: {foreign}"
            if sv
            else "The account has {total} devices, {heard} of them heard on the network right now. Tick the ones to add. "
            "A device left unticked is skipped and remembered, and can be added later under Configure. "
            "A ticked device that is not heard is connected as soon as it shows up.\n\nOn the network but not in the account: {foreign}"
        ),
        "data": {"devices": "Enheter" if sv else "Devices"},
    }
    devices_opt = dict(devices_cfg)
    devices_opt["description"] = (
        "Kontot har {total} enheter ({new} nya), och {heard} hörs på nätet just nu. Ikryssade enheter finns i Home Assistant. "
        "Ta bort krysset för att hoppa över en enhet: den kommer ihåg och erbjuds inte som ny igen.\n\nPå nätet men inte i kontot: {foreign}"
        if sv
        else "The account has {total} devices ({new} new), {heard} heard on the network right now. Ticked devices are in Home Assistant. "
        "Untick a device to skip it: it is remembered and not offered as new again.\n\nOn the network but not in the account: {foreign}"
    )
    errors = {"login_error": ("Inloggningen misslyckades: {msg} ({code})" if sv else "Login failed: {msg} ({code})")}
    return {
        "config": {
            "step": {"user": user, "scan": scan, "devices": devices_cfg},
            "error": errors,
            "abort": {
                "already_configured": "Det här Smart Life-kontot är redan tillagt."
                if sv
                else "This Smart Life account is already added.",
                "cloud_error": (
                    "Kunde inte läsa Smart Life-kontot: {error}"
                    if sv
                    else "Could not read the Smart Life account: {error}"
                ),
            },
        },
        "options": {
            "step": {
                "init": {
                    "title": "Sök efter enheter" if sv else "Search for devices",
                    "description": (
                        "Söker på det lokala nätet efter Tuya-enheter och uppdaterar adresser. Med rutan ikryssad hämtas också nya enheter och nycklar från Smart Life-kontot, "
                        "till exempel efter att en enhet parats om."
                        if sv
                        else "Searches the local network for Tuya devices and updates addresses. With the box ticked, new devices and keys are also fetched from the Smart Life account, "
                        "for example after a device was paired again."
                    ),
                    "data": {
                        "fetch_cloud": "Hämta enheter och nycklar från Smart Life-kontot"
                        if sv
                        else "Fetch devices and keys from the Smart Life account"
                    },
                },
                "user": {**user, "title": "Logga in igen" if sv else "Log in again"},
                "scan": scan,
                "devices": devices_opt,
            },
            "error": errors,
            "abort": {
                "cloud_error": (
                    "Kunde inte läsa Smart Life-kontot: {error}"
                    if sv
                    else "Could not read the Smart Life account: {error}"
                ),
                "wrong_account": (
                    "Det är ett annat Smart Life-konto än det som lades till."
                    if sv
                    else "That is a different Smart Life account from the one added."
                ),
            },
        },
    }


for lang in ("en", "sv"):
    (P / "translations" / f"{lang}.json").write_text(json.dumps(texts(lang), indent=2, ensure_ascii=False) + "\n")
(P / "strings.json").write_text(json.dumps(texts("en"), indent=2, ensure_ascii=False) + "\n")
print("written")
