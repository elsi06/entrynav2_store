"""Build the native MINI settings plugin for EntryNav2 002.176.001."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
NAME = 'MiniExtensions'
sys.path.insert(0, str(HERE))
import store_texts  # noqa: E402


def layout(package, generated, *, store_access=False):
    root = ET.Element('pluginApps')
    # CCarSelectionSettingsActivityGenerated::build binds state 600 to layout 42073.
    # hmimycarselectionsettings.pba contains the unconditional list item/focus 3782.
    app = ET.SubElement(root, 'pluginApp', applicationType='Custom', applicationWeight='202',
                        entryButtonFocusID='32750', insertStateID='600', insertAfterFocusID='3782',
                        text='MINI Extensions')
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
    label_model(3, 'MINI Extensions')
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
    # label None: a raDataModel for data such as an SSID. label '': a textIdModel whose text ID menu.cpp
    # sets, so the HMI shows the message in the iDrive language (store_texts.py).
    def component(parent, tag, model, label=None, action=None, cid=None):
        nonlocal serial
        if label is None:
            if model not in dynamic:
                model_type = 'raBoolModel' if tag == 'checkbox' else 'raDataModel'
                sub(models, model_type, id=str(model))
                dynamic.add(model)
        else:
            label_model(model, label)
        attrs = {'id':str(cid if cid is not None else serial), 'model':str(model)}
        if cid is None:
            serial += 1
        if action is not None:
            register(action)
            attrs['action'] = str(7000+action)
        return sub(parent, tag, attrs)
    home = state(10, 3, 'MINI Extensions')
    component(home,'button',101,'Home Wi-Fi',20)
    wifi = state(11,101,'Home Wi-Fi')
    component(wifi,'label',40,'')
    component(wifi,'label',41)
    component(wifi,'button',102,'Search networks',21)
    component(wifi,'button',103,'Refresh status',22)
    component(wifi,'button',104,'Turn off home Wi-Fi',23)
    component(wifi,'button',540,'Saved networks',300)
    if store_access:
        component(wifi,'button',554,'Internet access',313)
        access = state(73,554,'Internet access')
        for model, label, title, action in [(555,556,'GitHub only (Store and apps)',314),
                                           (557,558,'Full internet access',315)]:
            label_model(label,title)
            component(access,'checkbox',model,action=action).set('textModel',str(label))
        component(access,'label',40,'')
    saved = state(70,540,'Saved networks')
    component(saved,'label',541,'')
    # Fixed component IDs 2200-2217: menu.cpp hides empty list rows and paging on short lists.
    for i in range(6):
        component(saved,'button',542+i,action=301+i,cid=2210+i)
    component(saved,'button',106,'More networks',307,cid=2216)
    profile = state(71,548,'Saved network')
    component(profile,'label',549)
    component(profile,'button',116,'Connect',308)
    component(profile,'button',550,'',309)
    component(profile,'button',551,'Delete network',310)
    component(profile,'label',40,'')
    confirm = state(72,551,'Delete network')
    component(confirm,'label',549)
    component(confirm,'button',552,'Cancel',311)
    component(confirm,'button',553,'Delete network permanently',312)
    nets = state(12,105,'Networks found')
    component(nets,'label',42,'')
    for i in range(6):
        component(nets,'button',50+i,action=30+i,cid=2200+i)
    component(nets,'button',106,'More networks',36,cid=2206)
    detail = state(13,107,'Connect to network')
    component(detail,'label',43)
    component(detail,'button',108,'Connect',24)
    component(detail,'button',109,'Enter password',25)
    component(detail,'button',45,'',28)
    component(detail,'label',46)
    component(detail,'label',40,'')
    sub(events, 'focusEvent', id='6014', target='14')
    pwd = sub(states, 'inputHmiState', id='14', text='Enter password', textModel='109', inputType='8')
    sub(models, 'raDataModel', id='44')
    # EntryEvo input type 8 is the alphanumeric password speller (7 is PIN).
    sub(sub(pwd, 'components'), 'input', id='2099', textModel='109', resultModel='44',
        action='7027', resultAction='7026', inputType='8')
    sub(actions, 'raAction', id='7026')
    sub(actions, 'raAction', id='7027')
    ET.indent(root)
    ET.ElementTree(root).write(package / f'{NAME}.xml', encoding='utf-8', xml_declaration=True)
    with zipfile.ZipFile(package / f'{NAME}_ALL_Texts.zip','w') as db:
        for locale in store_texts.LOCALES:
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
            header=header.replace(b'void readBool(bool& value) const;',
                b'void readBool(bool& value) const;\n    void readWString(BasicString<unsigned short>& value) const;')
            header=header.replace(b'class Parcel {', b'template <typename T> class BasicString;\nclass Parcel {')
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
        layout(pkg,t/'actions.inc',store_access=extend_layout is not None)
        if extend_layout:
            extend_layout(pkg, t/'actions.inc')
        # Every builder writes English; translate each locale file into its display language.
        store_texts.localize(pkg/f'{NAME}_ALL_Texts.zip')
        (t/'store_texts.h').write_text(store_texts.header(), encoding='utf-8')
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
