use anyhow::{bail, ensure, Context, Result};
use gateway_transport_core::{
    certificate_identity::CertificateFingerprint,
    installation_registry::{
        InstallationId, InstallationRegistry, InstallationRegistryEntryConfig, TenantId,
        MAX_AUTHORIZED_FINGERPRINTS_PER_INSTALLATION, MAX_INSTALLATION_REGISTRY_CAPACITY,
        MAX_TENANTS_PER_INSTALLATION,
    },
};
use std::{
    collections::{HashMap, HashSet},
    ffi::OsString,
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    net::SocketAddr,
    path::{Path, PathBuf},
    process::{Command, Output},
    sync::atomic::{AtomicU64, Ordering},
};
use uuid::Uuid;

const ADMIN_STATE_FILE: &str = "installations.state";
const ADMIN_LOCK_FILE: &str = ".admin.lock";
const CONFIG_LIMIT: usize = 64 * 1024;
const MAX_CA_DAYS: u32 = 3_650;
const MAX_AGENT_DAYS: u32 = 825;
static TEMP_SEQUENCE: AtomicU64 = AtomicU64::new(0);

#[derive(Clone, Debug, Eq, PartialEq)]
struct Installation {
    id: String,
    tenants: Vec<String>,
    fingerprints: Vec<String>,
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
struct AdminState {
    installations: Vec<Installation>,
}

struct AdminLock(PathBuf);

impl Drop for AdminLock {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

pub fn run<I, S>(arguments: I) -> Result<()>
where
    I: IntoIterator<Item = S>,
    S: Into<String>,
{
    let args: Vec<String> = arguments.into_iter().map(Into::into).collect();
    let (command, rest) = args
        .split_first()
        .context("usage: gateway-admin <ca-init|ca-inspect|agent-keygen|installation-add|installation-new|issue-agent|authorize|fingerprint|revoke|gateway-export|agent-config> ...")?;
    match command.as_str() {
        "ca-init" => {
            expect_count(rest, 2, "ca-init <ca-directory> <valid-days>")?;
            create_agent_ca(Path::new(&rest[0]), parse_days(&rest[1], MAX_CA_DAYS)?)?;
        }
        "ca-inspect" => {
            expect_count(rest, 1, "ca-inspect <ca-directory>")?;
            inspect_agent_ca(Path::new(&rest[0]))?;
        }
        "agent-keygen" => {
            expect_count(
                rest,
                2,
                "agent-keygen <installation-uuid> <new-output-directory>",
            )?;
            create_agent_request(&rest[0], Path::new(&rest[1]))?;
        }
        "installation-add" => {
            expect_count(rest, 3, "installation-add <state-directory> <installation-uuid> <tenant-uuid[,tenant-uuid...]>")?;
            add_installation(Path::new(&rest[0]), &rest[1], &rest[2])?;
        }
        "installation-new" => {
            expect_count(
                rest,
                2,
                "installation-new <state-directory> <tenant-uuid[,tenant-uuid...]>",
            )?;
            create_installation(Path::new(&rest[0]), &rest[1])?;
        }
        "issue-agent" => {
            expect_count(rest, 6, "issue-agent <state-directory> <ca-directory> <installation-uuid> <approved-csr> <new-certificate-path> <valid-days>")?;
            issue_agent_certificate(
                Path::new(&rest[0]),
                Path::new(&rest[1]),
                &rest[2],
                Path::new(&rest[3]),
                Path::new(&rest[4]),
                parse_days(&rest[5], MAX_AGENT_DAYS)?,
            )?;
        }
        "authorize" => {
            expect_count(rest, 4, "authorize <state-directory> <ca-directory> <installation-uuid> <agent-certificate>")?;
            authorize_certificate(
                Path::new(&rest[0]),
                Path::new(&rest[1]),
                &rest[2],
                Path::new(&rest[3]),
            )?;
        }
        "fingerprint" => {
            expect_count(rest, 1, "fingerprint <certificate>")?;
            println!("{}", certificate_fingerprint(Path::new(&rest[0]))?);
        }
        "revoke" => {
            expect_count(
                rest,
                3,
                "revoke <state-directory> <installation-uuid> <canonical-sha256-fingerprint>",
            )?;
            remove_fingerprint(Path::new(&rest[0]), &rest[1], &rest[2])?;
        }
        "gateway-export" => {
            expect_count(
                rest,
                3,
                "gateway-export <state-directory> <base-gateway-config> <new-output-config>",
            )?;
            export_gateway_config(
                Path::new(&rest[0]),
                Path::new(&rest[1]),
                Path::new(&rest[2]),
            )?;
        }
        "agent-config" => {
            expect_count(rest, 9, "agent-config <installation-uuid> <gateway-wss> <gateway-hostname> <gateway-socket> <fixed-upstream> <gateway-ca> <agent-cert> <agent-key> <new-output-config>")?;
            write_agent_config(
                &rest[0],
                &rest[1],
                &rest[2],
                &rest[3],
                &rest[4],
                &rest[5],
                &rest[6],
                &rest[7],
                Path::new(&rest[8]),
            )?;
        }
        _ => bail!("unknown command {command:?}"),
    }
    Ok(())
}

fn expect_count(args: &[String], expected: usize, usage: &str) -> Result<()> {
    ensure!(args.len() == expected, "usage: gateway-admin {usage}");
    Ok(())
}

fn parse_days(text: &str, maximum: u32) -> Result<u32> {
    let days: u32 = text.parse().context("validity days must be an integer")?;
    ensure!(
        days > 0 && days <= maximum,
        "validity days must be in 1..={maximum}"
    );
    Ok(days)
}

fn parse_installation_id(value: &str) -> Result<InstallationId> {
    value
        .parse::<InstallationId>()
        .map_err(|error| anyhow::anyhow!("invalid canonical installation UUID: {error}"))
}

fn parse_tenant_ids(value: &str) -> Result<Vec<String>> {
    let tenants: Vec<String> = value.split(',').map(str::trim).map(str::to_owned).collect();
    ensure!(
        !tenants.is_empty() && tenants.len() <= MAX_TENANTS_PER_INSTALLATION,
        "tenant count must be in 1..={MAX_TENANTS_PER_INSTALLATION}"
    );
    let mut seen = HashSet::new();
    for tenant in &tenants {
        let parsed = tenant
            .parse::<TenantId>()
            .map_err(|error| anyhow::anyhow!("invalid canonical tenant UUID: {error}"))?;
        ensure!(seen.insert(parsed), "duplicate tenant UUID");
    }
    Ok(tenants)
}

fn ensure_private_dir(path: &Path) -> Result<()> {
    let metadata = fs::symlink_metadata(path)
        .with_context(|| format!("inspect administrative directory {}", path.display()))?;
    ensure!(
        metadata.file_type().is_dir(),
        "administrative directory must not be a symlink"
    );
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        ensure!(
            metadata.permissions().mode() & 0o777 == 0o700,
            "administrative directory must have mode 0700"
        );
    }
    #[cfg(not(unix))]
    bail!("administrative key operations require Unix file permission checks");
    Ok(())
}

fn ensure_private_file(path: &Path) -> Result<()> {
    let metadata = fs::symlink_metadata(path)
        .with_context(|| format!("inspect private file {}", path.display()))?;
    ensure!(
        metadata.file_type().is_file(),
        "private file must be a regular non-symlink file"
    );
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        ensure!(
            metadata.permissions().mode() & 0o777 == 0o600,
            "private file must have mode 0600"
        );
    }
    #[cfg(not(unix))]
    bail!("private key operations require Unix file permission checks");
    Ok(())
}

#[cfg(unix)]
fn set_mode(path: &Path, mode: u32) -> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    fs::set_permissions(path, fs::Permissions::from_mode(mode))?;
    Ok(())
}

#[cfg(not(unix))]
fn set_mode(_path: &Path, _mode: u32) -> Result<()> {
    bail!("secure credential permissions are unsupported on this platform")
}

fn create_dir_mode(path: &Path, mode: u32) -> Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        let mut builder = fs::DirBuilder::new();
        builder.mode(mode).create(path)?;
    }
    #[cfg(not(unix))]
    {
        let _ = mode;
        fs::create_dir(path)?;
    }
    Ok(())
}

fn secure_create_options() -> OpenOptions {
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options
}

fn ensure_parent(path: &Path) -> Result<&Path> {
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let metadata = fs::symlink_metadata(parent)
        .with_context(|| format!("inspect parent directory {}", parent.display()))?;
    ensure!(
        metadata.file_type().is_dir(),
        "output parent must be a real directory"
    );
    Ok(parent)
}

fn temp_path(parent: &Path, label: &str) -> PathBuf {
    let sequence = TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed);
    parent.join(format!(".{label}.{}.{}.tmp", std::process::id(), sequence))
}

fn create_scratch_dir(parent: &Path, label: &str) -> Result<PathBuf> {
    for _ in 0..32 {
        let path = temp_path(parent, label);
        match create_dir_mode(&path, 0o700) {
            Ok(()) => return Ok(path),
            Err(_error) if path.exists() => continue,
            Err(error) => {
                return Err(error).with_context(|| {
                    format!(
                        "create private temporary directory under {}",
                        parent.display()
                    )
                })
            }
        }
    }
    bail!("could not allocate a unique private temporary directory")
}

fn write_new_file(path: &Path, contents: &[u8], mode: u32) -> Result<()> {
    let parent = ensure_parent(path)?;
    let name = path
        .file_name()
        .context("output path requires a file name")?
        .to_string_lossy();
    let lock_path = parent.join(format!(".{name}.create.lock"));
    let _lock = secure_create_options().open(&lock_path).with_context(|| {
        format!(
            "output is locked or already being created: {}",
            path.display()
        )
    })?;
    let scratch = temp_path(parent, &name);
    let result: Result<()> = (|| {
        let mut file = secure_create_options().open(&scratch)?;
        file.write_all(contents)?;
        file.sync_all()?;
        set_mode(&scratch, mode)?;
        fs::hard_link(&scratch, path)
            .with_context(|| format!("refuse to overwrite existing output {}", path.display()))?;
        sync_dir(parent)?;
        Ok(())
    })();
    let _ = fs::remove_file(&scratch);
    let _ = fs::remove_file(&lock_path);
    result
}

fn write_replacement(path: &Path, contents: &[u8], mode: u32) -> Result<()> {
    let parent = ensure_parent(path)?;
    if path.exists() {
        let metadata = fs::symlink_metadata(path)?;
        ensure!(
            metadata.file_type().is_file(),
            "refuse to replace non-regular state file"
        );
    }
    let name = path
        .file_name()
        .context("output path requires a file name")?
        .to_string_lossy();
    let scratch = temp_path(parent, &name);
    let result: Result<()> = (|| {
        let mut file = secure_create_options().open(&scratch)?;
        file.write_all(contents)?;
        file.sync_all()?;
        set_mode(&scratch, mode)?;
        fs::rename(&scratch, path)
            .with_context(|| format!("atomically replace {}", path.display()))?;
        sync_dir(parent)?;
        Ok(())
    })();
    let _ = fs::remove_file(&scratch);
    result
}

fn sync_dir(path: &Path) -> Result<()> {
    File::open(path)?.sync_all()?;
    Ok(())
}

fn open_bounded(path: &Path, limit: usize) -> Result<Vec<u8>> {
    let metadata =
        fs::symlink_metadata(path).with_context(|| format!("inspect file {}", path.display()))?;
    ensure!(
        metadata.file_type().is_file(),
        "input must be a regular non-symlink file"
    );
    let mut bytes = Vec::with_capacity(metadata.len().min(limit as u64) as usize);
    File::open(path)?
        .take(limit as u64 + 1)
        .read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= limit, "input exceeds {limit} bytes");
    Ok(bytes)
}

fn acquire_admin_lock(state_dir: &Path) -> Result<AdminLock> {
    ensure_private_dir(state_dir)?;
    let path = state_dir.join(ADMIN_LOCK_FILE);
    let mut file = secure_create_options()
        .open(&path)
        .context("another admin operation holds the state lock, or a stale .admin.lock needs operator review")?;
    writeln!(file, "pid={}", std::process::id())?;
    file.sync_all()?;
    Ok(AdminLock(path))
}

fn ensure_state_dir(path: &Path) -> Result<()> {
    match fs::symlink_metadata(path) {
        Ok(_) => ensure_private_dir(path),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            create_dir_mode(path, 0o700).with_context(|| {
                format!("create administrative state directory {}", path.display())
            })?;
            ensure_private_dir(path)
        }
        Err(error) => Err(error).context("inspect administrative state directory"),
    }
}

impl AdminState {
    fn parse(text: &str) -> Result<Self> {
        let mut state = Self::default();
        for line in text
            .lines()
            .map(str::trim)
            .filter(|line| !line.is_empty() && !line.starts_with('#'))
        {
            let (key, value) = line
                .split_once('=')
                .context("invalid admin state line; expected key=value")?;
            ensure!(
                key.trim() == "installation",
                "unknown admin state key {:?}",
                key.trim()
            );
            let fields: Vec<_> = value.split('|').collect();
            ensure!(fields.len() == 3, "admin installation record must be UUID|TENANT_UUID[,TENANT_UUID...]|FINGERPRINT[,FINGERPRINT...]");
            state.installations.push(Installation {
                id: fields[0].trim().to_owned(),
                tenants: fields[1]
                    .split(',')
                    .map(str::trim)
                    .filter(|part| !part.is_empty())
                    .map(str::to_owned)
                    .collect(),
                fingerprints: fields[2]
                    .split(',')
                    .map(str::trim)
                    .filter(|part| !part.is_empty())
                    .map(str::to_owned)
                    .collect(),
            });
        }
        state.validate()?;
        Ok(state)
    }

    fn serialize(&self) -> Result<Vec<u8>> {
        self.validate()?;
        let mut output =
            String::from("# gateway-admin-state-v1; local operator data; never commit\n");
        for installation in &self.installations {
            output.push_str("installation=");
            output.push_str(&installation.id);
            output.push('|');
            output.push_str(&installation.tenants.join(","));
            output.push('|');
            output.push_str(&installation.fingerprints.join(","));
            output.push('\n');
        }
        ensure!(
            output.len() <= CONFIG_LIMIT,
            "administrative state exceeds 64 KiB"
        );
        Ok(output.into_bytes())
    }

    fn validate(&self) -> Result<()> {
        ensure!(
            self.installations.len() <= MAX_INSTALLATION_REGISTRY_CAPACITY,
            "too many installations"
        );
        let mut ids = HashSet::new();
        let mut fingerprints = HashSet::new();
        let mut active = Vec::new();
        for installation in &self.installations {
            let id = parse_installation_id(&installation.id)?;
            ensure!(ids.insert(id), "duplicate installation UUID");
            ensure!(
                !installation.tenants.is_empty()
                    && installation.tenants.len() <= MAX_TENANTS_PER_INSTALLATION,
                "tenant count must be in 1..={MAX_TENANTS_PER_INSTALLATION}"
            );
            let mut tenants = HashSet::new();
            for text in &installation.tenants {
                let tenant = text
                    .parse::<TenantId>()
                    .map_err(|error| anyhow::anyhow!("invalid canonical tenant UUID: {error}"))?;
                ensure!(tenants.insert(tenant), "duplicate tenant UUID");
            }
            ensure!(
                installation.fingerprints.len() <= MAX_AUTHORIZED_FINGERPRINTS_PER_INSTALLATION,
                "too many authorized fingerprints"
            );
            for text in &installation.fingerprints {
                let fingerprint = text.parse::<CertificateFingerprint>()?;
                ensure!(
                    fingerprints.insert(fingerprint),
                    "duplicate certificate fingerprint across installations"
                );
            }
            if !installation.fingerprints.is_empty() {
                active.push(InstallationRegistryEntryConfig::new(
                    installation.id.clone(),
                    installation.tenants.clone(),
                    true,
                    installation.fingerprints.clone(),
                ));
            }
        }
        InstallationRegistry::new(active)
            .context("validate active records using InstallationRegistry")?;
        Ok(())
    }

    fn read(dir: &Path) -> Result<Self> {
        let path = dir.join(ADMIN_STATE_FILE);
        if !path.exists() {
            return Ok(Self::default());
        }
        ensure_private_file(&path)?;
        let bytes = open_bounded(&path, CONFIG_LIMIT)?;
        Self::parse(std::str::from_utf8(&bytes).context("admin state must be UTF-8")?)
    }

    fn write(&self, dir: &Path) -> Result<()> {
        let path = dir.join(ADMIN_STATE_FILE);
        if path.exists() {
            ensure_private_file(&path)?;
        }
        write_replacement(&path, &self.serialize()?, 0o600)
    }
}

fn with_state_lock<T>(dir: &Path, action: impl FnOnce(&mut AdminState) -> Result<T>) -> Result<T> {
    ensure_state_dir(dir)?;
    let _lock = acquire_admin_lock(dir)?;
    let mut state = AdminState::read(dir)?;
    let value = action(&mut state)?;
    state.validate()?;
    state.write(dir)?;
    Ok(value)
}

fn add_installation(state_dir: &Path, id: &str, tenant_csv: &str) -> Result<()> {
    let id = parse_installation_id(id)?.to_string();
    let tenants = parse_tenant_ids(tenant_csv)?;
    with_state_lock(state_dir, |state| {
        ensure!(
            !state.installations.iter().any(|entry| entry.id == id),
            "installation already exists; no record was overwritten"
        );
        state.installations.push(Installation {
            id: id.clone(),
            tenants,
            fingerprints: Vec::new(),
        });
        Ok(())
    })?;
    println!("registered installation {id} in pending state; no certificate is authorized yet");
    Ok(())
}

fn create_installation(state_dir: &Path, tenant_csv: &str) -> Result<()> {
    let tenants = parse_tenant_ids(tenant_csv)?;
    let id = Uuid::new_v4().to_string();
    with_state_lock(state_dir, |state| {
        ensure!(
            !state.installations.iter().any(|entry| entry.id == id),
            "generated UUID already exists"
        );
        state.installations.push(Installation {
            id: id.clone(),
            tenants,
            fingerprints: Vec::new(),
        });
        Ok(())
    })?;
    println!("{id}");
    Ok(())
}

fn create_agent_ca(output_dir: &Path, days: u32) -> Result<()> {
    let parent = ensure_parent(output_dir)?;
    let output_name = output_dir
        .file_name()
        .context("CA output directory requires a name")?
        .to_string_lossy();
    let lock_path = parent.join(format!(".{output_name}.create.lock"));
    let _lock = secure_create_options().open(&lock_path).context(
        "CA output is locked or already being created; existing CA material is never overwritten",
    )?;
    ensure!(
        !output_dir.exists(),
        "CA output directory already exists; refusing to overwrite CA material"
    );
    let scratch = create_scratch_dir(parent, "gateway-agent-ca")?;
    let result: Result<()> = (|| {
        let key = scratch.join("agent-ca.key");
        let cert = scratch.join("agent-ca.crt");
        let subject = format!(
            "/CN=External Gateway Agent CA/serialNumber=valid-{}-days",
            days
        );
        let output = openssl([
            OsString::from("req"),
            OsString::from("-new"),
            OsString::from("-x509"),
            OsString::from("-newkey"),
            OsString::from("rsa:3072"),
            OsString::from("-nodes"),
            OsString::from("-keyout"),
            key.as_os_str().to_owned(),
            OsString::from("-out"),
            cert.as_os_str().to_owned(),
            OsString::from("-days"),
            OsString::from(days.to_string()),
            OsString::from("-subj"),
            OsString::from(subject),
            OsString::from("-addext"),
            OsString::from("basicConstraints=critical,CA:TRUE,pathlen:0"),
            OsString::from("-addext"),
            OsString::from("keyUsage=critical,keyCertSign,cRLSign"),
            OsString::from("-addext"),
            OsString::from("subjectKeyIdentifier=hash"),
        ])?;
        let _ = output;
        set_mode(&key, 0o600)?;
        set_mode(&cert, 0o644)?;
        ensure_private_file(&key)?;
        let _ = inspect_ca_text(&cert)?;
        fs::rename(&scratch, output_dir)
            .context("publish CA directory atomically without overwriting existing material")?;
        sync_dir(parent)?;
        Ok(())
    })();
    let _ = fs::remove_dir_all(&scratch);
    let _ = fs::remove_file(&lock_path);
    result?;
    println!("created Agent CA certificate and mode-0600 private key in {}; keep this directory outside Gateway and Agent runtime deployments", output_dir.display());
    Ok(())
}

fn inspect_ca_text(cert: &Path) -> Result<String> {
    let output = openssl([
        OsString::from("x509"),
        OsString::from("-in"),
        cert.as_os_str().to_owned(),
        OsString::from("-noout"),
        OsString::from("-subject"),
        OsString::from("-issuer"),
        OsString::from("-dates"),
        OsString::from("-text"),
        OsString::from("-fingerprint"),
        OsString::from("-sha256"),
    ])?;
    String::from_utf8(output.stdout).context("OpenSSL certificate inspection was not UTF-8")
}

fn inspect_agent_ca(ca_dir: &Path) -> Result<()> {
    let (text, _) = validate_agent_ca(ca_dir)?;
    print!("{text}");
    println!("private-key-mode=0600");
    Ok(())
}

fn validate_agent_ca(ca_dir: &Path) -> Result<(String, PathBuf)> {
    ensure_private_dir(ca_dir)?;
    let key = ca_dir.join("agent-ca.key");
    ensure_private_file(&key)?;
    let cert = ca_dir.join("agent-ca.crt");
    let _ = open_bounded(&cert, CONFIG_LIMIT)?;
    let text = inspect_ca_text(&cert)?;
    ensure!(
        text.contains("CA:TRUE") && text.contains("Certificate Sign"),
        "Agent CA constraints or key usage are missing"
    );
    openssl([
        OsString::from("verify"),
        OsString::from("-CAfile"),
        cert.as_os_str().to_owned(),
        cert.as_os_str().to_owned(),
    ])
    .context("Agent CA certificate must be a valid self-signed trust root")?;
    let certificate_key = openssl([
        OsString::from("x509"),
        OsString::from("-in"),
        cert.as_os_str().to_owned(),
        OsString::from("-pubkey"),
        OsString::from("-noout"),
    ])?;
    let private_key = openssl([
        OsString::from("pkey"),
        OsString::from("-in"),
        key.as_os_str().to_owned(),
        OsString::from("-pubout"),
    ])?;
    ensure!(
        certificate_key.stdout == private_key.stdout,
        "Agent CA certificate does not match its private key"
    );
    Ok((text, cert))
}

fn create_agent_request(installation: &str, output_dir: &Path) -> Result<()> {
    let installation = parse_installation_id(installation)?.to_string();
    let parent = ensure_parent(output_dir)?;
    let name = output_dir
        .file_name()
        .context("Agent output directory requires a name")?
        .to_string_lossy();
    let lock_path = parent.join(format!(".{name}.create.lock"));
    let _lock = secure_create_options()
        .open(&lock_path)
        .context("Agent credential output is locked or already being created")?;
    ensure!(
        !output_dir.exists(),
        "Agent output directory already exists; refusing to overwrite its private key or CSR"
    );
    let scratch = create_scratch_dir(parent, "gateway-agent-request")?;
    let result: Result<()> = (|| {
        let key = scratch.join("agent.key");
        let csr = scratch.join("agent.csr");
        openssl([
            OsString::from("req"),
            OsString::from("-new"),
            OsString::from("-newkey"),
            OsString::from("rsa:3072"),
            OsString::from("-nodes"),
            OsString::from("-keyout"),
            key.as_os_str().to_owned(),
            OsString::from("-out"),
            csr.as_os_str().to_owned(),
            OsString::from("-subj"),
            OsString::from(format!("/CN={installation}")),
            OsString::from("-addext"),
            OsString::from(format!(
                "subjectAltName=URI:urn:coltrack:installation:{installation}"
            )),
            OsString::from("-addext"),
            OsString::from("keyUsage=critical,digitalSignature,keyEncipherment"),
            OsString::from("-addext"),
            OsString::from("extendedKeyUsage=clientAuth"),
        ])?;
        set_mode(&key, 0o600)?;
        set_mode(&csr, 0o644)?;
        ensure_private_dir(&scratch)?;
        ensure_private_file(&key)?;
        verify_csr_subject(&csr, &installation)?;
        fs::rename(&scratch, output_dir)
            .context("publish Agent request directory without overwriting existing material")?;
        sync_dir(parent)?;
        Ok(())
    })();
    let _ = fs::remove_dir_all(&scratch);
    let _ = fs::remove_file(&lock_path);
    result?;
    println!("created Agent CSR and installation-local mode-0600 key in {}; transfer only agent.csr to the administrator", output_dir.display());
    Ok(())
}

fn verify_csr_subject(csr: &Path, installation: &str) -> Result<()> {
    openssl([
        OsString::from("req"),
        OsString::from("-in"),
        csr.as_os_str().to_owned(),
        OsString::from("-noout"),
        OsString::from("-verify"),
    ])?;
    let output = openssl([
        OsString::from("req"),
        OsString::from("-in"),
        csr.as_os_str().to_owned(),
        OsString::from("-noout"),
        OsString::from("-subject"),
        OsString::from("-nameopt"),
        OsString::from("RFC2253"),
    ])?;
    let subject = String::from_utf8(output.stdout)?;
    ensure!(
        subject.trim() == format!("subject=CN={installation}"),
        "CSR subject must contain only the registered installation UUID as CN"
    );
    Ok(())
}

fn issue_agent_certificate(
    state_dir: &Path,
    ca_dir: &Path,
    installation_id: &str,
    csr: &Path,
    certificate_output: &Path,
    days: u32,
) -> Result<()> {
    ensure!(
        days <= MAX_AGENT_DAYS,
        "Agent certificate validity must not exceed {MAX_AGENT_DAYS} days"
    );
    let (_, ca_cert) = validate_agent_ca(ca_dir)?;
    let ca_key = ca_dir.join("agent-ca.key");
    ensure_private_file(&ca_key)?;
    ensure_ca_valid_for(&ca_cert, days)?;
    let id = parse_installation_id(installation_id)?.to_string();
    verify_csr_subject(csr, &id)?;
    let parent = ensure_parent(certificate_output)?;
    ensure!(
        !certificate_output.exists(),
        "certificate output already exists; refusing to overwrite"
    );
    ensure_state_dir(state_dir)?;
    let _lock = acquire_admin_lock(state_dir)?;
    let mut state = AdminState::read(state_dir)?;
    let index = state
        .installations
        .iter()
        .position(|record| record.id == id)
        .context("installation must be explicitly registered before certificate issuance")?;
    let scratch = create_scratch_dir(parent, "gateway-agent-issued")?;
    let issued = scratch.join("agent.crt");
    let ext = scratch.join("agent.ext");
    let serial = openssl([
        OsString::from("rand"),
        OsString::from("-hex"),
        OsString::from("16"),
    ])?;
    let serial = String::from_utf8(serial.stdout)?.trim().to_owned();
    ensure!(
        serial.len() == 32 && serial.bytes().all(|byte| byte.is_ascii_hexdigit()),
        "OpenSSL returned an invalid certificate serial"
    );
    let ext_text = format!(
        "[agent_client]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=critical,clientAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\nsubjectAltName=URI:urn:coltrack:installation:{id}\n"
    );
    fs::write(&ext, ext_text)?;
    set_mode(&ext, 0o600)?;
    let result = (|| {
        openssl([
            OsString::from("x509"),
            OsString::from("-req"),
            OsString::from("-in"),
            csr.as_os_str().to_owned(),
            OsString::from("-CA"),
            ca_cert.as_os_str().to_owned(),
            OsString::from("-CAkey"),
            ca_key.as_os_str().to_owned(),
            OsString::from("-set_serial"),
            OsString::from(format!("0x{serial}")),
            OsString::from("-days"),
            OsString::from(days.to_string()),
            OsString::from("-extfile"),
            ext.as_os_str().to_owned(),
            OsString::from("-extensions"),
            OsString::from("agent_client"),
            OsString::from("-copy_extensions"),
            OsString::from("none"),
            OsString::from("-out"),
            issued.as_os_str().to_owned(),
        ])?;
        let fingerprint = certificate_fingerprint(&issued)?;
        ensure!(
            !state
                .installations
                .iter()
                .flat_map(|record| &record.fingerprints)
                .any(|old| old == &fingerprint),
            "certificate fingerprint is already registered"
        );
        state.installations[index]
            .fingerprints
            .push(fingerprint.clone());
        state.validate()?;
        let certificate = open_bounded(&issued, CONFIG_LIMIT)?;
        write_new_file(certificate_output, &certificate, 0o644)?;
        if let Err(error) = state.write(state_dir) {
            let _ = fs::remove_file(certificate_output);
            return Err(error);
        }
        println!("issued Agent certificate for {id}; SHA-256 DER fingerprint={fingerprint}; validity-days={days}");
        Ok(())
    })();
    let _ = fs::remove_dir_all(&scratch);
    result
}

fn ensure_ca_valid_for(ca_cert: &Path, agent_days: u32) -> Result<()> {
    let seconds = agent_days
        .checked_mul(24 * 60 * 60)
        .context("validity interval overflow")?;
    openssl([
        OsString::from("x509"),
        OsString::from("-in"),
        ca_cert.as_os_str().to_owned(),
        OsString::from("-checkend"),
        OsString::from(seconds.to_string()),
        OsString::from("-noout"),
    ])
    .context("Agent CA expires before the requested certificate validity period")?;
    Ok(())
}

fn authorize_certificate(
    state_dir: &Path,
    ca_dir: &Path,
    installation_id: &str,
    cert: &Path,
) -> Result<()> {
    ensure_private_dir(ca_dir)?;
    let ca_cert = ca_dir.join("agent-ca.crt");
    let id = parse_installation_id(installation_id)?.to_string();
    verify_agent_certificate(&ca_cert, cert, &id)?;
    let fingerprint = certificate_fingerprint(cert)?;
    with_state_lock(state_dir, |state| {
        let index = state
            .installations
            .iter()
            .position(|record| record.id == id)
            .context(
                "installation must be explicitly registered before authorizing a certificate",
            )?;
        ensure!(
            !state
                .installations
                .iter()
                .flat_map(|record| &record.fingerprints)
                .any(|old| old == &fingerprint),
            "certificate fingerprint is already authorized"
        );
        state.installations[index]
            .fingerprints
            .push(fingerprint.clone());
        Ok(())
    })?;
    println!("authorized certificate fingerprint {fingerprint} for installation {id}");
    Ok(())
}

fn verify_agent_certificate(ca_cert: &Path, cert: &Path, installation_id: &str) -> Result<()> {
    openssl([
        OsString::from("verify"),
        OsString::from("-purpose"),
        OsString::from("sslclient"),
        OsString::from("-CAfile"),
        ca_cert.as_os_str().to_owned(),
        cert.as_os_str().to_owned(),
    ])
    .context("certificate is not valid for Agent client authentication under this Agent CA")?;
    let output = openssl([
        OsString::from("x509"),
        OsString::from("-in"),
        cert.as_os_str().to_owned(),
        OsString::from("-noout"),
        OsString::from("-ext"),
        OsString::from("extendedKeyUsage"),
    ])?;
    let eku = String::from_utf8(output.stdout)?;
    ensure!(
        eku.contains("TLS Web Client Authentication"),
        "Agent certificate lacks clientAuth EKU"
    );
    let output = openssl([
        OsString::from("x509"),
        OsString::from("-in"),
        cert.as_os_str().to_owned(),
        OsString::from("-noout"),
        OsString::from("-ext"),
        OsString::from("subjectAltName"),
    ])?;
    let san = String::from_utf8(output.stdout)?;
    ensure!(
        san.contains(&format!("URI:urn:coltrack:installation:{installation_id}")),
        "Agent certificate SAN does not match the target installation"
    );
    Ok(())
}

fn certificate_fingerprint(cert: &Path) -> Result<String> {
    let output = openssl([
        OsString::from("x509"),
        OsString::from("-in"),
        cert.as_os_str().to_owned(),
        OsString::from("-outform"),
        OsString::from("DER"),
    ])?;
    ensure!(
        !output.stdout.is_empty(),
        "certificate has empty DER encoding"
    );
    Ok(CertificateFingerprint::from_der(&output.stdout).to_hex())
}

fn remove_fingerprint(state_dir: &Path, installation_id: &str, fingerprint: &str) -> Result<()> {
    let id = parse_installation_id(installation_id)?.to_string();
    let fingerprint = fingerprint.parse::<CertificateFingerprint>()?.to_hex();
    with_state_lock(state_dir, |state| {
        let record = state
            .installations
            .iter_mut()
            .find(|record| record.id == id)
            .context("installation does not exist")?;
        let index = record
            .fingerprints
            .iter()
            .position(|value| value == &fingerprint)
            .context("fingerprint is not authorized for this installation")?;
        record.fingerprints.remove(index);
        Ok(())
    })?;
    println!("removed fingerprint authorization {fingerprint} for {id}; apply the exported config and restart Gateway to terminate existing sessions");
    Ok(())
}

fn export_gateway_config(state_dir: &Path, base_config: &Path, output_config: &Path) -> Result<()> {
    let _ = fs::symlink_metadata(state_dir).context("admin state directory does not exist")?;
    ensure_private_dir(state_dir)?;
    let _lock = acquire_admin_lock(state_dir)?;
    let state = AdminState::read(state_dir)?;
    state.validate()?;
    let active: Vec<_> = state
        .installations
        .iter()
        .filter(|record| !record.fingerprints.is_empty())
        .collect();
    let base = open_bounded(base_config, CONFIG_LIMIT)?;
    let text = std::str::from_utf8(&base).context("Gateway base config must be UTF-8")?;
    let mut lines = Vec::new();
    let mut scalar_values = HashMap::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            lines.push(line.to_owned());
            continue;
        }
        let (key, value) = line
            .split_once('=')
            .context("invalid Gateway base config line; expected key=value")?;
        let key = key.trim();
        let value = value.trim();
        if matches!(
            key,
            "installation"
                | "installation_id"
                | "tenant_id"
                | "authorized_fingerprints"
                | "registry_mode"
        ) {
            continue;
        }
        ensure!(
            gateway_keys().contains(&key),
            "unknown Gateway configuration key {key:?}"
        );
        ensure!(
            scalar_values
                .insert(key.to_owned(), value.to_owned())
                .is_none(),
            "duplicate Gateway configuration key {key:?}"
        );
        lines.push(line.to_owned());
    }
    validate_gateway_scalars(&scalar_values)?;
    lines.push("registry_mode=explicit".to_owned());
    for record in active {
        lines.push(format!(
            "installation={}|{}|{}",
            record.id,
            record.tenants.join(","),
            record.fingerprints.join(",")
        ));
    }
    let mut output = lines.join("\n");
    output.push('\n');
    validate_gateway_config(&output)?;
    ensure!(
        output.len() <= CONFIG_LIMIT,
        "exported Gateway config exceeds 64 KiB"
    );
    write_new_file(output_config, output.as_bytes(), 0o600)?;
    println!("wrote validated Gateway config to {}; inspect it, install it atomically, then restart Gateway", output_config.display());
    Ok(())
}

fn gateway_keys() -> HashSet<&'static str> {
    [
        "agent_listen",
        "http_listen",
        "max_handshakes",
        "server_cert",
        "server_key",
        "agent_ca",
        "upstream_host",
    ]
    .into_iter()
    .collect()
}

fn validate_gateway_scalars(values: &HashMap<String, String>) -> Result<()> {
    for key in [
        "agent_listen",
        "http_listen",
        "server_cert",
        "server_key",
        "agent_ca",
        "upstream_host",
    ] {
        ensure!(
            values.get(key).is_some_and(|value| !value.is_empty()),
            "Gateway base config is missing required key {key}"
        );
    }
    let _: SocketAddr = values["agent_listen"]
        .parse()
        .context("invalid Gateway agent_listen socket")?;
    let http: SocketAddr = values["http_listen"]
        .parse()
        .context("invalid Gateway http_listen socket")?;
    ensure!(
        http.ip().is_loopback(),
        "Gateway HTTP listener must remain loopback-only"
    );
    if let Some(admission) = values.get("max_handshakes") {
        let admission: usize = admission
            .parse()
            .context("max_handshakes must be an integer")?;
        ensure!(
            (1..=1_024).contains(&admission),
            "max_handshakes must be 1..=1024"
        );
    }
    Ok(())
}

fn validate_gateway_config(text: &str) -> Result<()> {
    ensure!(text.len() <= CONFIG_LIMIT, "Gateway config exceeds 64 KiB");
    let mut scalars = HashMap::new();
    let mut entries = Vec::new();
    let mut registry_mode = None;
    for line in text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with('#'))
    {
        let (key, value) = line
            .split_once('=')
            .context("invalid Gateway config line")?;
        let key = key.trim();
        let value = value.trim();
        if key == "installation" {
            let fields: Vec<_> = value.split('|').map(str::trim).collect();
            ensure!(
                fields.len() == 3 && fields.iter().all(|field| !field.is_empty()),
                "invalid installation config record"
            );
            entries.push(InstallationRegistryEntryConfig::new(
                fields[0],
                fields[1]
                    .split(',')
                    .map(str::trim)
                    .map(str::to_owned)
                    .collect(),
                true,
                fields[2]
                    .split(',')
                    .map(str::trim)
                    .map(str::to_owned)
                    .collect(),
            ));
            continue;
        }
        if key == "registry_mode" {
            ensure!(
                registry_mode.replace(value.to_owned()).is_none(),
                "duplicate registry_mode"
            );
            ensure!(value == "explicit", "registry_mode must be explicit");
            continue;
        }
        ensure!(
            gateway_keys().contains(&key),
            "unknown Gateway configuration key {key:?}"
        );
        ensure!(
            scalars.insert(key.to_owned(), value.to_owned()).is_none(),
            "duplicate Gateway configuration key {key:?}"
        );
    }
    validate_gateway_scalars(&scalars)?;
    InstallationRegistry::new(entries)
        .context("validate exported entries using InstallationRegistry")?;
    ensure!(
        registry_mode.as_deref() == Some("explicit"),
        "Gateway export must select explicit registry mode"
    );
    Ok(())
}

fn write_agent_config(
    id: &str,
    gateway_wss: &str,
    gateway_hostname: &str,
    gateway_socket: &str,
    upstream: &str,
    gateway_ca: &str,
    agent_cert: &str,
    agent_key: &str,
    output: &Path,
) -> Result<()> {
    let id = parse_installation_id(id)?.to_string();
    ensure!(
        gateway_wss.starts_with("wss://") && !gateway_wss.contains(['\n', '\r', '=']),
        "gateway_wss must be a safe wss:// URI"
    );
    ensure!(
        !gateway_hostname.is_empty() && !gateway_hostname.contains(['\n', '\r', '=']),
        "invalid gateway_hostname"
    );
    let _: SocketAddr = gateway_socket
        .parse()
        .context("gateway_socket must be a socket address")?;
    let _: SocketAddr = upstream
        .parse()
        .context("fixed upstream must be a socket address")?;
    for (name, value) in [
        ("gateway_ca", gateway_ca),
        ("agent_cert", agent_cert),
        ("agent_key", agent_key),
    ] {
        ensure!(
            !value.is_empty() && !value.contains(['\n', '\r', '=']),
            "invalid {name} path"
        );
    }
    let text = format!(
        "gateway_wss={gateway_wss}\ngateway_hostname={gateway_hostname}\ngateway_socket={gateway_socket}\ninstallation_id={id}\nupstream={upstream}\ngateway_ca={gateway_ca}\nagent_cert={agent_cert}\nagent_key={agent_key}\n"
    );
    validate_agent_config(&text)?;
    ensure!(text.len() <= CONFIG_LIMIT, "Agent config exceeds 64 KiB");
    write_new_file(output, text.as_bytes(), 0o600)?;
    println!("wrote validated Agent config to {} (mode 0600); it contains credential paths, not private key contents", output.display());
    Ok(())
}

fn validate_agent_config(text: &str) -> Result<()> {
    let allowed: HashSet<&str> = [
        "gateway_wss",
        "gateway_hostname",
        "gateway_socket",
        "installation_id",
        "upstream",
        "gateway_ca",
        "agent_cert",
        "agent_key",
    ]
    .into_iter()
    .collect();
    let mut values = HashMap::new();
    for line in text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with('#'))
    {
        let (key, value) = line.split_once('=').context("invalid Agent config line")?;
        ensure!(
            allowed.contains(key.trim()),
            "unknown Agent config key {:?}",
            key.trim()
        );
        ensure!(
            values.insert(key.trim(), value.trim()).is_none(),
            "duplicate Agent config key {:?}",
            key.trim()
        );
    }
    for key in allowed {
        ensure!(
            values.get(key).is_some_and(|value| !value.is_empty()),
            "Agent config is missing {key}"
        );
    }
    parse_installation_id(values["installation_id"])?;
    let _: SocketAddr = values["gateway_socket"]
        .parse()
        .context("invalid gateway_socket")?;
    let _: SocketAddr = values["upstream"].parse().context("invalid upstream")?;
    ensure!(
        values["gateway_wss"].starts_with("wss://"),
        "gateway_wss must use TLS"
    );
    Ok(())
}

fn openssl<I>(args: I) -> Result<Output>
where
    I: IntoIterator<Item = OsString>,
{
    let output = Command::new("openssl")
        .args(args)
        .output()
        .context("cannot execute OpenSSL; install the system OpenSSL command-line tool")?;
    ensure!(
        output.status.success(),
        "OpenSSL operation failed with status {}",
        output.status
    );
    Ok(output)
}

#[cfg(test)]
mod tests {
    use super::*;

    const INSTALL_A: &str = "11111111-1111-4111-8111-111111111111";
    const TENANT_A: &str = "22222222-2222-4222-8222-222222222222";
    const TENANT_B: &str = "33333333-3333-4333-8333-333333333333";

    fn fp(byte: u8) -> String {
        CertificateFingerprint::from_der(&[byte]).to_hex()
    }

    #[test]
    fn state_accepts_pending_installation_and_validates_active_registry() {
        let state = AdminState {
            installations: vec![Installation {
                id: INSTALL_A.into(),
                tenants: vec![TENANT_A.into(), TENANT_B.into()],
                fingerprints: vec![fp(1), fp(2)],
            }],
        };
        let serialized = String::from_utf8(state.serialize().unwrap()).unwrap();
        let parsed = AdminState::parse(&serialized).unwrap();
        assert_eq!(parsed, state);
        let pending = AdminState {
            installations: vec![Installation {
                id: INSTALL_A.into(),
                tenants: vec![TENANT_A.into()],
                fingerprints: vec![],
            }],
        };
        assert!(pending.validate().is_ok());
    }

    #[test]
    fn state_rejects_duplicate_installation_and_global_fingerprint_owner() {
        let record = Installation {
            id: INSTALL_A.into(),
            tenants: vec![TENANT_A.into()],
            fingerprints: vec![fp(1)],
        };
        let duplicate_id = AdminState {
            installations: vec![
                record.clone(),
                Installation {
                    id: INSTALL_A.into(),
                    tenants: vec![TENANT_B.into()],
                    fingerprints: vec![fp(2)],
                },
            ],
        };
        assert!(duplicate_id.validate().is_err());
        let duplicate_fp = AdminState {
            installations: vec![
                record,
                Installation {
                    id: "44444444-4444-4444-8444-444444444444".into(),
                    tenants: vec![TENANT_B.into()],
                    fingerprints: vec![fp(1)],
                },
            ],
        };
        assert!(duplicate_fp.validate().is_err());
    }

    #[test]
    fn exported_gateway_config_uses_explicit_registry_and_loopback_http() {
        let base = "agent_listen=127.0.0.1:8443\nhttp_listen=127.0.0.1:8080\nserver_cert=/run/gateway.crt\nserver_key=/run/gateway.key\nagent_ca=/run/agent-ca.crt\nupstream_host=localhost:8080\ninstallation_id=aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa\ntenant_id=bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb\nauthorized_fingerprints=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc\n";
        let parsed = parse_installation_id(INSTALL_A).unwrap();
        let state = AdminState {
            installations: vec![Installation {
                id: parsed.to_string(),
                tenants: vec![TENANT_A.into(), TENANT_B.into()],
                fingerprints: vec![fp(1)],
            }],
        };
        let scalars = HashMap::from([
            ("agent_listen".to_owned(), "127.0.0.1:8443".to_owned()),
            ("http_listen".to_owned(), "127.0.0.1:8080".to_owned()),
            ("server_cert".to_owned(), "/run/gateway.crt".to_owned()),
            ("server_key".to_owned(), "/run/gateway.key".to_owned()),
            ("agent_ca".to_owned(), "/run/agent-ca.crt".to_owned()),
            ("upstream_host".to_owned(), "localhost:8080".to_owned()),
        ]);
        validate_gateway_scalars(&scalars).unwrap();
        assert!(base.contains("installation_id="));
        let exported = format!(
            "{}\nregistry_mode=explicit\ninstallation={}|{},{}|{}\n",
            base.lines().take(6).collect::<Vec<_>>().join("\n"),
            state.installations[0].id,
            TENANT_A,
            TENANT_B,
            fp(1)
        );
        validate_gateway_config(&exported).unwrap();
        assert!(
            validate_gateway_config(&exported.replace("127.0.0.1:8080", "0.0.0.0:8080")).is_err()
        );
    }

    #[test]
    fn agent_config_is_bounded_tls_only_and_rejects_unknown_fields() {
        let text = format!("gateway_wss=wss://gateway.example.invalid:443/tunnel\ngateway_hostname=gateway.example.invalid\ngateway_socket=127.0.0.1:443\ninstallation_id={INSTALL_A}\nupstream=127.0.0.1:9000\ngateway_ca=/etc/agent/gateway-ca.pem\nagent_cert=/etc/agent/agent.crt\nagent_key=/etc/agent/agent.key\n");
        validate_agent_config(&text).unwrap();
        assert!(validate_agent_config(&(text.clone() + "unknown=true\n")).is_err());
        assert!(validate_agent_config(&text.replace("wss://", "ws://")).is_err());
    }
}
