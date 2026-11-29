fn main() {
    // MSVC otherwise embeds the link time in the PE header. Use a deterministic
    // linker timestamp for the Python extension; other targets are unchanged.
    if std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc") {
        println!("cargo:rustc-link-arg-cdylib=/Brepro");
    }
}
