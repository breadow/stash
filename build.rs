use std::{env, path::PathBuf, process::Command};
fn main() {
    println!("cargo:rerun-if-changed=assets/stash.ico");
    println!("cargo:rerun-if-changed=app.rc");
    if env::var("TARGET").unwrap().ends_with("windows-gnu") {
        let out = PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("app.o");
        assert!(
            Command::new("windres.exe")
                .args(["-i", "app.rc", "-O", "coff", "-o"])
                .arg(&out)
                .status()
                .unwrap()
                .success()
        );
        println!("cargo:rustc-link-arg-bin=stash={}", out.display());
    }
}
