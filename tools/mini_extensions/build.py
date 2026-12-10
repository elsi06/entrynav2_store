"""Build the native MINI settings plugin for EntryNav2 002.176.001."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import string
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
NAME = 'MiniExtensions'
GROUPS = (string.ascii_lowercase, string.ascii_uppercase, string.digits, string.punctuation + ' ')


def layout(package, generated):
    root = ET.Element('pluginApps')
    # CCarSelectionSettingsActivityGenerated::build binds state 600 to layout 42073.
    # hmimycarselectionsettings.pba contains the unconditional list item/focus 3782.
    app = ET.SubElement(root, 'pluginApp', applicationType='Custom', applicationWeight='202',
                        entryButtonFocusID='32750', insertStateID='600', insertAfterFocusID='3782',
                        text='MINI Erweiterungen')
    sub = ET.SubElement
    sub(sub(app, 'entryButton', action='2', id='1', model='3', imageModel='4'), 'properties')
    actions = sub(app, 'actions')
    models = sub(app, 'models')
    events = sub(app, 'events')
    states = sub(app, 'hmiStates')
    texts = {}
    def label_model(mid, value):
        if mid in texts:
            assert texts[mid] == value
            return
        texts[mid] = value
        sub(sub(models, 'textIdModel', id=str(mid), textId=str(mid)), 'synonyms')
    label_model(3, 'MINI Erweiterungen')
    sub(models, 'imageIdModel', id='4', imageId='55001')
    def state(sid, mid, title):
        label_model(mid, title)
        sub(events, 'focusEvent', id=str(6000+sid), target=str(sid))
        return sub(sub(states, 'hmiState', id=str(sid), text=title, textModel=str(mid)), 'components')
    registered = set()
    def register(action):
        if action not in registered:
            sub(actions, 'raAction', id=str(action if action == 2 else 7000+action))
            registered.add(action)
    register(2)
    serial = 2000
    dynamic = set()
    def component(parent, tag, model, label=None, action=None):
        nonlocal serial
        if label is None:
            if model not in dynamic:
                sub(models, 'raDataModel', id=str(model))
                dynamic.add(model)
        else:
            label_model(model, label)
        attrs = {'id':str(serial), 'model':str(model)}
        serial += 1
        if action is not None:
            register(action)
            attrs['action'] = str(7000+action)
        return sub(parent, tag, attrs)
    home = state(10, 3, 'MINI Erweiterungen')
    component(home,'button',101,'Heim-WLAN',20)
    wifi = state(11,101,'Heim-WLAN')
    component(wifi,'label',40)
    component(wifi,'label',41)
    component(wifi,'button',102,'Netze suchen',21)
    component(wifi,'button',103,'Status aktualisieren',22)
    component(wifi,'button',104,'Heim-WLAN deaktivieren',23)
    component(wifi,'button',540,'Gespeicherte WLANs',300)
    saved = state(70,540,'Gespeicherte WLANs')
    component(saved,'label',541)
    for i in range(6):
        component(saved,'button',542+i,action=301+i)
    component(saved,'button',106,'Weitere Netze',307)
    profile = state(71,548,'Gespeichertes WLAN')
    component(profile,'label',549)
    component(profile,'button',116,'Verbinden',308)
    component(profile,'button',550,action=309)
    component(profile,'button',551,'WLAN löschen',310)
    component(profile,'label',40)
    confirm = state(72,551,'WLAN löschen')
    component(confirm,'label',549)
    component(confirm,'button',552,'Abbrechen',311)
    component(confirm,'button',553,'WLAN endgültig löschen',312)
    nets = state(12,105,'Gefundene WLANs')
    component(nets,'label',42)
    for i in range(6):
        component(nets,'button',50+i,action=30+i)
    component(nets,'button',106,'Weitere Netze',36)
    detail = state(13,107,'WLAN verbinden')
    component(detail,'label',43)
    component(detail,'button',108,'Mit gespeichertem Schlüssel verbinden',24)
    component(detail,'button',109,'Schlüssel eingeben',25)
    pwd = state(14,109,'Schlüssel eingeben')
    component(pwd,'label',44)
    for i,title in enumerate(('Kleinbuchstaben','Großbuchstaben','Ziffern','Sonderzeichen')):
        component(pwd,'button',110+i,title,60+i)
        group = state(15+i,110+i,title)
        component(group,'label',44)
        component(group,'button',114,'Eingabe übernehmen',64)
        component(group,'button',115,'Letztes Zeichen löschen',65)
        for char in GROUPS[i]:
            code = ord(char)
            component(group,'button',400+code,'Leerzeichen' if char==' ' else char,100+code)
    component(pwd,'button',115,'Letztes Zeichen löschen',65)
    component(pwd,'button',116,'Verbinden',26)
    ET.indent(root)
    ET.ElementTree(root).write(package / f'{NAME}.xml', encoding='utf-8', xml_declaration=True)
    with zipfile.ZipFile(package / f'{NAME}_ALL_Texts.zip','w') as db:
        for locale in ('de','en-UK','en-US','fr-FR','fr-CA','es-ES','es-US','it','pt','ru','pl','nl','sv','tr','zh-CN','ja','ko'):
            db.writestr(locale+'.txt',f'100000={locale}\n'+''.join(f'{i}={text}\n' for i,text in sorted(texts.items())))
    generated.write_text(''.join(f'    addAction(app, {a if a == 2 else 7000+a}, action<{a}>);\n' for a in sorted(registered)))


def build(emulator, out, *, extend_layout=None, extra_sources=()):
    sys.path.insert(0,str(emulator/'android_auto'))
    from build import arm_compiler
    from native_menu.build_menu import VERSION, SHA
    product = emulator/'build/product'
    entries = json.loads((product/'index.json').read_bytes())['entries']
    def blob(name):
        return product/'blobs'/entries[name]['blob']
    archive = emulator/f"build/android-auto/entrynav2-{VERSION.rsplit('.', 1)[0]}/source.tar.gz"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA:
        raise ValueError('PluginApp-Framework: Prüfsumme abweichend')
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists(): raise FileExistsError(out)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        t=Path(tmp)
        kit=t/'kit'
        pkg=kit/NAME
        pkg.mkdir(parents=True)
        with tarfile.open(archive) as tar:
            def content(name):
                return tar.extractfile(f'EntryNav2-Android-Auto-{VERSION}/'+name).read()
            (t/'bmw_framework.cpp').write_bytes(content('hmiapp/bmw_framework.cpp'))
            header=content('hmiapp/bmw_framework.hpp')
            marker=b'void updateModel(unsigned modelId, bool value);'
            assert header.count(marker)==1
            (t/'bmw_framework.hpp').write_bytes(header.replace(marker, marker+b'\n    void updateModel(unsigned, const BasicString<unsigned short>&);'))
            manifest=ET.fromstring(content('hmiapp/EntryAad.manifest').replace(b'EntryAad',NAME.encode()))
            manifest.find('.//pluginAppConnector/id').text='212'
            ET.ElementTree(manifest).write(pkg/f'{NAME}.manifest',encoding='utf-8',xml_declaration=True)
            (pkg/'LICENSE.md').write_bytes(content('LICENSE.md'))
        (pkg/'NOTICE').write_text(
            'Required Notice: Copyright (c) 2026 Jiraiya43 - EntryNav2 (EntryEvo) Android Auto\n'
            f'Plugin framework and adapted manifest from https://github.com/Jiraiya43/EntryNav2-Android-Auto/tree/v{VERSION}.\n'
            'PolyForm Noncommercial 1.0.0. See LICENSE.md.\n'
        )
        with zipfile.ZipFile(pkg/f'{NAME}_ALL_Images.zip','w') as images:
            images.writestr('55001.png', (HERE/'store-icon.png').read_bytes())
        layout(pkg,t/'actions.inc')
        if extend_layout:
            extend_layout(pkg, t/'actions.inc')
        cc,*flags=arm_compiler()
        cxx=os.environ.get('ARM_CXX',str(cc).removesuffix('gcc')+'g++')
        crypto=next(k for k in entries if k.endswith('/libcrypto.so.1.0.0') and 'blob' in entries[k])
        libs=[blob('opt/hmi/lib/'+n) for n in ('libAppFramework.A.so','libCoreFramework.A.so')]
        subprocess.run([cxx,*(f for f in flags if f not in ('-std=gnu11','-no-pie')),
            '-std=c++11','-fPIC','-fvisibility=hidden','-fvisibility-inlines-hidden','-fno-exceptions','-fno-rtti',
            '-fno-sized-deallocation','-shared','-nostdlib','-I',t,t/'bmw_framework.cpp',HERE/'menu.cpp',*extra_sources,*libs,blob(crypto),
            '-l:libstdc++.so.6','-ldl','-lc','-Wl,-z,defs','-Wl,--allow-shlib-undefined',
            f'-Wl,-soname,lib{NAME}.so','-o',pkg/f'lib{NAME}.so'],check=True)
        helpers=kit/'mini-extensions';helpers.mkdir()
        for name in ('wifi.sh','lease.sh'):shutil.copy2(HERE/name,helpers/name)
        kit.rename(out)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('output',type=Path)
    parser.add_argument('--emulator',type=Path,default=HERE.parents[2]/'EntryEvo-Emulator')
    args=parser.parse_args()
    build(args.emulator.resolve(),args.output.resolve())
