fn main() {
    for resource in ["resources.rc", "translator.ico", "app.manifest"] {
        println!("cargo:rerun-if-changed={resource}");
    }
    embed_resource::compile("resources.rc", embed_resource::NONE)
        .manifest_required()
        .expect("Failed to embed application icon and manifest");
}
