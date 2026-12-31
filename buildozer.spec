[app]
title = Dota Replay JSON
package.name = dotareplayjson
package.domain = org.dotareplay
source.dir = .
source.include_exts = py,json,kv,ttf,txt
source.exclude_dirs = .venv,replays_cache,__pycache__,.git,.github,bin,.buildozer,android,samples,docs,examples,build,dist,release_assets,tests
version = 1.1.1

# zstandard compiled via local recipe (android/recipes/zstandard -> ./recipes/zstandard)
p4a.local_recipes = ./recipes
requirements = python3,kivy==2.3.1,libbz2,zstandard,numpy,https://files.pythonhosted.org/packages/e4/04/d52c7016b04b6c5108f26691f9d33ec82a9b65d041f1a9c771137693d618/protobuf-7.36.2-py3-none-any.whl,requests,urllib3,charset-normalizer,idna,certifi,rich,pyjnius
services = Replaybg:dota_json/android_bg_service.py:foreground:foregroundServiceType=dataSync

orientation = all
fullscreen = 0
android.permissions = INTERNET,ACCESS_NETWORK_STATE,READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE,WAKE_LOCK,FOREGROUND_SERVICE,FOREGROUND_SERVICE_DATA_SYNC,POST_NOTIFICATIONS
android.api = 34
android.minapi = 24
android.ndk = 28c
android.archs = arm64-v8a
android.accept_sdk_license = True
android.skip_update = True
android.allow_backup = True
android.copy_libs = 1
log_level = 2

[buildozer]
log_level = 2
warn_on_root = 1
