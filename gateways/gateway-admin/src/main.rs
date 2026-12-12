fn main() {
    if let Err(error) = gateway_admin::run(std::env::args().skip(1)) {
        eprintln!("gateway-admin: {error:#}");
        std::process::exit(1);
    }
}
