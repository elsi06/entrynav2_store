"""Add Store settings to the native Apps menu."""
import xml.etree.ElementTree as ET
import zipfile


def extend(package, actions):
    path = package / "MiniExtensions.xml"
    tree = ET.parse(path)
    app = tree.find("pluginApp")
    labels = {
        930: 'Store settings',
        931: 'Update store',
        932: 'Check for updates',
        933: 'Checking update …',
        934: 'Ready for next HMI start',
        935: 'Store is up to date',
        936: 'Update failed',
        937: 'Update available',
        938: '',
        963: 'Release notes',
        964: 'No release notes available',
        965: 'Next page',
        966: 'Previous page',
        967: 'Next page',
        3740: 'Restart iDrive',
        3741: 'Park first. Use at your own risk.',
        3742: 'Cancel',
        3743: 'Agree and restart',
        3744: 'Restart requested',
        3745: 'Restart failed',
        3760: 'The update may fail.',
        3761: 'iDrive may stop working permanently.',
        3762: 'Display and audio will pause.',
        3763: 'Keep power connected.',
        3764: 'Agree and update',
        3770: 'Restart head unit',
        3771: 'Load Android Auto on startup.',
        968: 'Previous page',
    }
    for model_id, text_id in ((940, 930), (941, 931), (942, 932), (945, 938), (946, 963), (3770, 3770), (974, 938), (977, 963), (975, 965), (976, 966)):
        model = ET.SubElement(app.find("models"), "textIdModel", id=str(model_id), textId=str(text_id))
        ET.SubElement(model, "synonyms")
    for model_id in (*range(3740, 3744), 3760, 3761, 3762):
        model = ET.SubElement(app.find("models"), "textIdModel", id=str(model_id), textId=str(model_id))
        ET.SubElement(model, "synonyms")
    for model_id in (943, 944, 970, 971, 972, 973):
        ET.SubElement(app.find("models"), "raDataModel", id=str(model_id))
    for action_id in (950, 951, 952, 953, 960, 961, 3746, 3747, 3772):
        ET.SubElement(app.find("actions"), "raAction", id=str(action_id))
    app_controls = app.find('./hmiStates/hmiState[@id="90"]/components')
    first_button = list(app_controls).index(app_controls.find("button"))
    app_controls.insert(first_button, ET.Element("button", id="3773", model="3770", action="3772"))
    home = app.find('./hmiStates/hmiState[@id="10"]/components')
    ET.SubElement(home, "button", id="2940", model="940", action="950")
    ET.SubElement(app.find("events"), "focusEvent", id="6950", target="95")
    # Opening Store settings focuses Update store when offered, otherwise the check.
    ET.SubElement(app.find("events"), "focusEvent", id="6951", target="2944")
    ET.SubElement(app.find("events"), "focusEvent", id="6952", target="2945")
    panel = ET.SubElement(app.find("hmiStates"), "hmiState", id="95", text="Store", textModel="940")
    controls = ET.SubElement(panel, "components")
    for i, model in enumerate((943, 944, 945)):
        ET.SubElement(controls, "label", id=str(2941+i), model=str(model))
    ET.SubElement(controls, "button", id="2944", model="941", action="951")
    ET.SubElement(controls, "button", id="2945", model="942", action="952")
    ET.SubElement(controls, "button", id="2946", model="946", action="953")
    ET.SubElement(app.find("events"), "focusEvent", id="6960", target="96")
    reader = ET.SubElement(app.find("hmiStates"), "hmiState", id="96", text="Release notes", textModel="977")
    body = ET.SubElement(reader, "components")
    for model in (970, 971, 972, 973, 974):
        ET.SubElement(body, "label", id=str(2000+model), model=str(model))
    ET.SubElement(body, "button", id="2975", model="975", action="960")
    ET.SubElement(body, "button", id="2976", model="976", action="961")
    confirmation = ET.SubElement(app.find("hmiStates"), "hmiState", id="3750",
                                 text="Restart iDrive", textModel="3740")
    box = ET.SubElement(confirmation, "components")
    ET.SubElement(box, "label", id="3751", model="3741")
    for component, model in ((3765, 3760), (3766, 3761), (3767, 3762)):
        ET.SubElement(box, "label", id=str(component), model=str(model))
    ET.SubElement(box, "button", id="3752", model="3742", action="3746")
    ET.SubElement(box, "button", id="3753", model="3743", action="3747")
    ET.SubElement(app.find("events"), "focusEvent", id="3754", target="3750")
    ET.SubElement(app.find("events"), "focusEvent", id="3755", target="3752")
    ids = [node.get("id") for node in app.iter() if "id" in node.attrib]
    if len(ids) != len(set(ids)):
        raise ValueError("Overlapping Store settings IDs")
    tree.write(path, encoding="utf-8", xml_declaration=True)
    path = package / "MiniExtensions_ALL_Texts.zip"
    with zipfile.ZipFile(path) as catalog:
        originals = {name: catalog.read(name) for name in catalog.namelist()}
    with zipfile.ZipFile(path, "w") as catalog:
        extra = "".join(f"{key}={value}\n" for key, value in labels.items()).encode()
        for name, data in originals.items():
            catalog.writestr(name, data.rstrip(b"\n") + b"\n" + extra)
    with actions.open("a") as stream:
        stream.write("    ::registerStoreUpdate(app);\n")
