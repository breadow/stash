@echo off
setlocal
set "PATH=%USERPROFILE%\.cache\stash-llvm\mingw64\bin;%USERPROFILE%\.cargo\bin;%PATH%"
set "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=gcc.exe"
set "RUSTFLAGS=-C link-self-contained=no --remap-path-prefix=%USERPROFILE%=USER --remap-path-prefix=%USERPROFILE:\=/%=USER"
set "CFLAGS_x86_64_pc_windows_gnu=%CFLAGS_x86_64_pc_windows_gnu% -ffile-prefix-map=%USERPROFILE%=USER -ffile-prefix-map=%USERPROFILE:\=/%=USER"
set "CARGO_TARGET_DIR=target\gnu"
cargo %*
