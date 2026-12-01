#!/usr/bin/env python3
"""Prepare the EXACT Tauri CLI 2.12.4 NSIS tools on disposable Windows CI.

Authenticated GitHub downloads avoid executing an incomplete public-CDN response.
Two attempts maximum; every archive/DLL must pass pinned SHA-256 AND the SHA-1
used by Tauri itself. No fallback to a different tool version or checksum bypass.
Pins: tauri-apps/tauri tag tauri-cli-v2.12.4, crates/tauri-bundler/src/bundle/windows/nsis/mod.rs;
SHA-256: official GitHub release asset digests (NSIS 3.13, utils 0.5.3).
"""
import hashlib,json,os,shutil,stat,subprocess,sys,tempfile
from pathlib import Path,PurePosixPath
from zipfile import ZipFile

NSIS=('tauri-apps/binary-releases','nsis-3.13','nsis-3.13.zip',
      'ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8',
      'db14f8af2ea346b786c6ae19343f61aaf5e09b8e',2363925)
PLUGIN=('tauri-apps/nsis-tauri-utils','nsis_tauri_utils-v0.5.3','nsis_tauri_utils.dll',
        '5ba143b5db4a87d32d6e7802e033330aae56cbceabe0d1e3ba41948385ad4709',
        '75197fee3c6a814fe035788d1c34ead39349b860',34304)
EXE_SHA1='6d45d4e8ccf18fe1fdac9164058f356102a2ecf2'
REQUIRED=('makensis.exe','Bin/makensis.exe','Stubs/lzma-x86-unicode','Stubs/lzma_solid-x86-unicode',
          'Include/MUI2.nsh','Include/FileFunc.nsh','Include/x64.nsh','Include/nsDialogs.nsh',
          'Include/WinMessages.nsh','Include/Win/COM.nsh','Include/Win/Propkey.nsh','Include/Win/RestartManager.nsh')

def verify(path,asset):
 data=Path(path).read_bytes()
 if len(data)!=asset[5] or hashlib.sha256(data).hexdigest()!=asset[3] or hashlib.sha1(data).hexdigest()!=asset[4]:
  raise ValueError('Pinned tool integrity mismatch: '+asset[2])

def download(asset,directory,run=subprocess.run):
 target=directory/asset[2]
 for attempt in (1,2):
  target.unlink(missing_ok=True)
  try:
   run(['gh','release','download',asset[1],'--repo',asset[0],'--pattern',asset[2],
        '--dir',str(directory)],check=True,timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   verify(target,asset)
   print(json.dumps({'tool':asset[2],'verified':True,'attempt':attempt}),flush=True)
   return target
  except (OSError,ValueError,subprocess.SubprocessError) as error:
   print(json.dumps({'tool':asset[2],'attempt':attempt,'error_type':type(error).__name__}),flush=True)
 raise RuntimeError('Tool download failed after two verified attempts: '+asset[2])

def unpack(archive,plugin,staging):
 verify(archive,NSIS);verify(plugin,PLUGIN)
 with ZipFile(archive) as z:
  for item in z.infolist():
   p=PurePosixPath(item.filename)
   if not p.parts or p.parts[0]!='nsis-3.13' or p.is_absolute() or '..' in p.parts or '\\' in item.filename or stat.S_ISLNK(item.external_attr>>16):
    raise ValueError('Unexpected path in pinned NSIS archive')
  z.extractall(staging)
 folder=staging/'nsis-3.13'
 if hashlib.sha1((folder/'NSIS.exe').read_bytes()).hexdigest()!=EXE_SHA1:
  raise ValueError('NSIS executable integrity mismatch')
 if not all((folder/name).is_file() for name in REQUIRED):raise ValueError('Incomplete NSIS package')
 target=folder/'Plugins/x86-unicode/additional/nsis_tauri_utils.dll'
 target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(plugin,target)
 verify(target,PLUGIN)
 return folder

def main():
 if sys.platform!='win32' or os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('RUNNER_OS')!='Windows':
  raise RuntimeError('Only disposable GitHub Windows runner is allowed')
 root=Path(__file__).resolve().parents[1]
 lock=json.loads((root/'desktop/package-lock.json').read_text())
 if lock['packages']['node_modules/@tauri-apps/cli']['version']!='2.12.4':
  raise RuntimeError('Audit NSIS pins for the new Tauri CLI before updating this helper')
 cache=Path(os.environ['LOCALAPPDATA'])/'tauri';cache.mkdir(parents=True,exist_ok=True)
 # This helper owns only the Tauri tool cache on this disposable VM.
 with tempfile.TemporaryDirectory(prefix='nexusbro-nsis-',dir=cache) as tmp:
  work=Path(tmp);archive=download(NSIS,work);plugin=download(PLUGIN,work)
  staged=unpack(archive,plugin,work);target=cache/'NSIS'
  if target.exists():shutil.rmtree(target)
  staged.rename(target)
 print(json.dumps({'nsis':'3.13','utils':'0.5.3','integrity_verified':True,'prepared':True}),flush=True)

if __name__=='__main__':main()
