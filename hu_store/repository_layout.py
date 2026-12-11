"""Add repository enrollment and browsing to the existing iDrive Apps menu."""
import string
import xml.etree.ElementTree as ET
import zipfile


def extend(package, generated):
    path = package / "MiniExtensions.xml"
    tree = ET.parse(path)
    app = tree.find("pluginApp")
    labels = {}
    serial = iter(range(10000, 11000))
    actions = set()
    models = set()

    def model(number, label=None):
        if number not in models:
            models.add(number)
            if label is None:
                ET.SubElement(app.find("models"), "raDataModel", id=str(number))
            else:
                labels[number] = label
                node = ET.SubElement(app.find("models"), "textIdModel", id=str(number), textId=str(number))
                ET.SubElement(node, "synonyms")
        return str(number)

    def button(parent, number, action, label=None, component=None):
        if action not in actions:
            actions.add(action)
            ET.SubElement(app.find("actions"), "raAction", id=str(action))
        ET.SubElement(parent, "button", id=str(component or next(serial)), model=model(number, label),
                      action=str(action))

    def line(parent, number):
        ET.SubElement(parent, "label", id=str(next(serial)), model=model(number))

    def message(parent, number):
        """A row for fixed messages: repository_menu.cpp sets a text ID, shown in the iDrive language."""
        if number not in models:
            models.add(number)
            node = ET.SubElement(app.find("models"), "textIdModel", id=str(number), textId="938")
            ET.SubElement(node, "synonyms")
        ET.SubElement(parent, "label", id=str(next(serial)), model=str(number))

    def state(number, title):
        ET.SubElement(app.find("events"), "focusEvent", id=str(8000 + number), target=str(number))
        panel = ET.SubElement(app.find("hmiStates"), "hmiState", id=str(number), text=title,
                              textModel=model(11000 + number, title))
        return ET.SubElement(panel, "components")

    home = app.find('./hmiStates/hmiState[@id="10"]/components')
    listing = state(1000, "Repositories")
    button(home, 12000, 5100, "Repositories")
    message(listing, 1110)
    button(listing, 1710, 5101, "Add repository")
    # Fixed component IDs: repository_menu.cpp hides empty rows and paging on short lists.
    for i in range(4):
        button(listing, 1120 + i, 5110 + i, component=10900 + i)
    button(listing, 1711, 5114, "Next page", component=10904)

    # build_image.order_home places App catalog before Repositories in the Apps menu.
    catalog = state(1004, "App catalog")
    button(home, 12010, 5120, "App catalog")
    message(catalog, 1140)
    for i in range(4):
        button(catalog, 1141 + i, 5121 + i, component=10910 + i)
    button(catalog, 1718, 5125, "Next page", component=10914)
    button(catalog, 1719, 5126, "Refresh catalog")

    keyboard = state(1001, "GitHub owner/repository")
    message(keyboard, 1112)
    line(keyboard, 1111)
    button(keyboard, 1712, 5102, "Look up repository")
    button(keyboard, 1713, 5103, "Backspace")
    for char in "/" + string.ascii_lowercase + string.digits + "-_." + string.ascii_uppercase:
        button(keyboard, 1800 + ord(char), 5200 + ord(char), char)

    review = state(1002, "Publisher SHA-256 (1/2)")
    for number in (1130, 1133, 1134):
        line(review, number)
    button(review, 1716, 5106, "Next: verify key")
    button(review, 1715, 5105, "Cancel")
    review = state(1003, "Publisher SHA-256 (2/2)")
    for number in (1131, 1135, 1136):
        line(review, number)
    message(review, 1137)
    button(review, 1714, 5104, "Trust and add")
    button(review, 1717, 5107, "Previous")
    button(review, 1715, 5105, "Cancel")
    ids = [node.get("id") for node in app.iter() if "id" in node.attrib]
    if len(ids) != len(set(ids)):
        raise ValueError("Overlapping repository menu IDs")
    tree.write(path, encoding="utf-8", xml_declaration=True)
    path = package / "MiniExtensions_ALL_Texts.zip"
    with zipfile.ZipFile(path) as archive:
        locales = {name: archive.read(name) for name in archive.namelist()}
    extra = "".join(f"{key}={value}\n" for key, value in labels.items()).encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, original in locales.items():
            archive.writestr(name, original.rstrip(b"\n") + b"\n" + extra)
    generated.write_text("".join(f"    addAction(app, {a}, action<{a}>);\n" for a in sorted(actions)))
