//! The request header, `{"protocol": "lp/l01/decode/1", "contract": {...}}`, held to the
//! rules of `contract/model.py` (strict, no extra keys). Anything else is a bad request.

use serde_json::{Map, Value};

pub const PROTOCOL: &str = "lp/l01/decode/1";
pub const SCALE_SUFFIX: &str = "__scale";
const MAX_DIGITS: i64 = 38;
const MAX_SAFE_INTEGER: i64 = (1 << 53) - 1;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Text,
    Integer,
    Amount,
    Date,
}

pub struct Field {
    pub name: String,
    pub kind: Kind,
    pub nullable: bool,
    pub scale: Option<u8>,
    /// For an amount: the position of its currency field.
    pub currency: Option<usize>,
}

pub struct Contract {
    pub fields: Vec<Field>,
    pub key_positions: Vec<usize>,
}

pub struct BadRequest;

/// `errors.is_safe_identifier`: `[A-Za-z0-9][A-Za-z0-9._-]{0,63}` and never `..`.
fn safe_identifier(text: &str) -> bool {
    let bytes = text.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= 64
        && bytes[0].is_ascii_alphanumeric()
        && bytes
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
        && !text.contains("..")
}

fn only_keys(object: &Map<String, Value>, allowed: &[&str]) -> Result<(), BadRequest> {
    if object.keys().all(|key| allowed.contains(&key.as_str())) {
        Ok(())
    } else {
        Err(BadRequest)
    }
}

fn identifier(value: Option<&Value>) -> Result<String, BadRequest> {
    match value {
        Some(Value::String(text)) if safe_identifier(text) => Ok(text.clone()),
        _ => Err(BadRequest),
    }
}

fn one_of(
    value: Option<&Value>,
    allowed: &[&str],
    default: Option<&str>,
) -> Result<(), BadRequest> {
    match value {
        None if default.is_some() => Ok(()),
        Some(Value::Null) if default == Some("null") => Ok(()),
        Some(Value::String(text)) if allowed.contains(&text.as_str()) => Ok(()),
        _ => Err(BadRequest),
    }
}

struct Raw {
    field: Field,
    currency_name: Option<String>,
    has_scale: bool,
}

fn field(value: &Value) -> Result<Raw, BadRequest> {
    let Value::Object(object) = value else {
        return Err(BadRequest);
    };
    only_keys(
        object,
        &[
            "name",
            "type",
            "nullable",
            "scale",
            "currency_field",
            "pii_class",
            "role",
        ],
    )?;
    let name = identifier(object.get("name"))?;
    let kind = match object.get("type") {
        Some(Value::String(text)) => match text.as_str() {
            "text" => Kind::Text,
            "integer" => Kind::Integer,
            "amount" => Kind::Amount,
            "date" => Kind::Date,
            _ => return Err(BadRequest),
        },
        _ => return Err(BadRequest),
    };
    let Some(Value::Bool(nullable)) = object.get("nullable") else {
        return Err(BadRequest);
    };
    let scale = match object.get("scale") {
        None | Some(Value::Null) => None,
        Some(Value::Number(number)) => match number.as_i64() {
            Some(scale) if (0..=MAX_DIGITS).contains(&scale) => u8::try_from(scale).ok(),
            _ => return Err(BadRequest),
        },
        _ => return Err(BadRequest),
    };
    let currency_name = match object.get("currency_field") {
        None | Some(Value::Null) => None,
        found => Some(identifier(found)?),
    };
    one_of(
        object.get("pii_class"),
        &["PUBLIC", "INTERNAL", "SENSITIVE", "PERSONAL"],
        Some("SENSITIVE"),
    )?;
    let roles = [
        "entity", "ledger", "period", "account", "currency", "side", "amount",
    ];
    one_of(object.get("role"), &roles, Some("null"))?;
    Ok(Raw {
        field: Field {
            name,
            kind,
            nullable: *nullable,
            scale,
            currency: None,
        },
        has_scale: scale.is_some(),
        currency_name,
    })
}

fn contract(value: &Value) -> Result<Contract, BadRequest> {
    let Value::Object(object) = value else {
        return Err(BadRequest);
    };
    only_keys(object, &["object", "version", "fields", "native_key"])?;
    identifier(object.get("object"))?;
    // `version: int = Field(ge=1)`, and the child re-canonicalises the contract, whose
    // integers stop at 2**53 - 1 (`canonical.MAX_SAFE_INTEGER`).
    match object.get("version") {
        Some(Value::Number(number))
            if number
                .as_i64()
                .is_some_and(|v| (1..=MAX_SAFE_INTEGER).contains(&v)) => {}
        _ => return Err(BadRequest),
    }
    let Some(Value::Array(items)) = object.get("fields") else {
        return Err(BadRequest);
    };
    let Some(Value::Array(keys)) = object.get("native_key") else {
        return Err(BadRequest);
    };
    if items.is_empty() || keys.is_empty() {
        return Err(BadRequest);
    }
    let raws = items.iter().map(field).collect::<Result<Vec<_>, _>>()?;
    let mut keys_text = Vec::new();
    for key in keys {
        let Value::String(text) = key else {
            return Err(BadRequest);
        };
        keys_text.push(text.as_str());
    }
    let position = |name: &str| raws.iter().position(|raw| raw.field.name == name);
    // SourceContract._consistent: the same problems, refused as one.
    let mut columns: Vec<String> = raws.iter().map(|raw| raw.field.name.clone()).collect();
    columns.extend(
        raws.iter()
            .filter(|r| r.field.kind == Kind::Amount)
            .map(|r| r.field.name.clone() + SCALE_SUFFIX),
    );
    let mut sorted = columns.clone();
    sorted.sort();
    sorted.dedup();
    let mut keys_sorted = keys_text.clone();
    keys_sorted.sort_unstable();
    keys_sorted.dedup();
    if sorted.len() != columns.len() || keys_sorted.len() != keys_text.len() {
        return Err(BadRequest);
    }
    let mut key_positions = Vec::new();
    for key in &keys_text {
        match position(key) {
            Some(at) if !raws[at].field.nullable => key_positions.push(at),
            _ => return Err(BadRequest),
        }
    }
    let mut fields = Vec::new();
    for raw in &raws {
        let mut found = Field {
            name: raw.field.name.clone(),
            ..raw.field
        };
        if raw.field.kind == Kind::Amount {
            let at = raw.currency_name.as_deref().and_then(position);
            match at {
                Some(at) if raws[at].field.kind == Kind::Text => found.currency = Some(at),
                _ => return Err(BadRequest),
            }
        } else if raw.has_scale || raw.currency_name.is_some() {
            return Err(BadRequest);
        }
        fields.push(found);
    }
    Ok(Contract {
        fields,
        key_positions,
    })
}

/// The header message's contract, or `BadRequest`.
pub fn parse_header(header: &[u8]) -> Result<Contract, BadRequest> {
    let value: Value = serde_json::from_slice(header).map_err(|_| BadRequest)?;
    let Value::Object(object) = &value else {
        return Err(BadRequest);
    };
    only_keys(object, &["protocol", "contract"])?;
    match object.get("protocol") {
        Some(Value::String(text)) if text == PROTOCOL => {}
        _ => return Err(BadRequest),
    }
    contract(object.get("contract").ok_or(BadRequest)?)
}
