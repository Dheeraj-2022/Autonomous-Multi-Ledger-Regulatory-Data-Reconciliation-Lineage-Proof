//! Typed decoding, as `decode/reference.py` does it: a record is accepted whole or rejected
//! whole, by its first failing field in contract order.

use crate::arrow::{Array, Rows};
use crate::contract::{Contract, Kind};
use crate::frames::{Column, Record};

/// `protocol.REJECT_CODES`, by index.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Code {
    FrameMalformed = 0,
    ColumnCountMismatch = 1,
    NullNotAllowed = 2,
    FieldMissing = 3,
    TextNotUtf8 = 4,
    ValueUnparseable = 5,
    AmountUnrepresentable = 6,
    CurrencyMalformed = 7,
}

/// One refused record: its index among the chunk's records and its field's position + 1.
pub struct Reject {
    pub index: u32,
    pub code: Code,
    pub field: u16,
}

enum Value<'a> {
    Null,
    Text(&'a [u8]),
    Integer(i64),
    Date(i32),
    Amount(i128, u8),
}

const MAX_INTEGER_TEXT: usize = 128;
const MAX_AMOUNT_TEXT: usize = 128;
const MAX_DIGITS: usize = 38;

fn integer(raw: &[u8]) -> Result<i64, Code> {
    let digits = raw.strip_prefix(b"-").unwrap_or(raw);
    if raw.len() > MAX_INTEGER_TEXT || digits.is_empty() || !digits.iter().all(u8::is_ascii_digit) {
        return Err(Code::ValueUnparseable);
    }
    let significant = &digits[digits
        .iter()
        .position(|d| *d != b'0')
        .unwrap_or(digits.len())..];
    if significant.len() > 19 {
        return Err(Code::ValueUnparseable);
    }
    let magnitude = significant
        .iter()
        .fold(0i128, |acc, d| acc * 10 + i128::from(d - b'0'));
    let number = if digits.len() < raw.len() {
        -magnitude
    } else {
        magnitude
    };
    i64::try_from(number).map_err(|_| Code::ValueUnparseable)
}

fn days_from_civil(year: i64, month: i64, day: i64) -> i64 {
    // Howard Hinnant's algorithm: days since 1970-01-01 in the proleptic Gregorian calendar.
    let year = if month <= 2 { year - 1 } else { year };
    let era = year.div_euclid(400);
    let year_of_era = year - era * 400;
    let month_index = (month + 9) % 12;
    let day_of_year = (153 * month_index + 2) / 5 + day - 1;
    let day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
    era * 146_097 + day_of_era - 719_468
}

/// `[0-9]{4}-[0-9]{2}-[0-9]{2}`, then a real date (`date.fromisoformat`: years 1 to 9999).
fn date(raw: &[u8]) -> Result<i32, Code> {
    let shape = raw.len() == 10
        && raw.iter().enumerate().all(|(i, b)| {
            if i == 4 || i == 7 {
                *b == b'-'
            } else {
                b.is_ascii_digit()
            }
        });
    if !shape {
        return Err(Code::ValueUnparseable);
    }
    let number = |range: std::ops::Range<usize>| {
        raw[range]
            .iter()
            .fold(0i64, |acc, d| acc * 10 + i64::from(d - b'0'))
    };
    let (year, month, day) = (number(0..4), number(5..7), number(8..10));
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let days_in_month = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => return Err(Code::ValueUnparseable),
    };
    if year < 1 || day < 1 || day > days_in_month {
        return Err(Code::ValueUnparseable);
    }
    i32::try_from(days_from_civil(year, month, day)).map_err(|_| Code::ValueUnparseable)
}

/// `Amount.from_text` and `Amount.__post_init__`, in their order of checks.
fn amount(raw: &[u8], scale: Option<u8>, currency: Option<&[u8]>) -> Result<(i128, u8), Code> {
    let Some(currency) = currency.filter(|c| c.is_ascii()) else {
        return Err(Code::CurrencyMalformed);
    };
    let unrepresentable = Err(Code::AmountUnrepresentable);
    let body = raw.strip_prefix(b"-").unwrap_or(raw);
    let (whole, fraction) = match body.iter().position(|b| *b == b'.') {
        Some(point) => (&body[..point], Some(&body[point + 1..])),
        None => (body, None),
    };
    let digits = |part: &[u8]| !part.is_empty() && part.iter().all(u8::is_ascii_digit);
    if raw.len() > MAX_AMOUNT_TEXT || !digits(whole) || fraction.is_some_and(|f| !digits(f)) {
        return unrepresentable;
    }
    let fraction = fraction.unwrap_or_default();
    let scale = match scale {
        Some(scale) => usize::from(scale),
        None => fraction.len(),
    };
    if scale > MAX_DIGITS || fraction.len() > scale {
        return unrepresentable;
    }
    let padding = scale - fraction.len();
    let all = whole
        .iter()
        .chain(fraction)
        .chain(std::iter::repeat_n(&b'0', padding));
    let mut magnitude = 0i128;
    let mut significant = 0usize;
    for digit in all {
        if significant > 0 || *digit != b'0' {
            significant += 1;
        }
        if significant > MAX_DIGITS {
            return unrepresentable;
        }
        magnitude = magnitude * 10 + i128::from(digit - b'0');
    }
    let shaped = currency.len() == 3 && currency.iter().all(u8::is_ascii_uppercase);
    if !shaped {
        return Err(Code::CurrencyMalformed);
    }
    let unscaled = if body.len() < raw.len() {
        -magnitude
    } else {
        magnitude
    };
    Ok((unscaled, scale as u8))
}

fn cell(chunk: &[u8], column: Column) -> Option<&[u8]> {
    match column {
        Column::Value { start, end } => Some(&chunk[start..end]),
        Column::Null | Column::Missing => None,
    }
}

fn row<'a>(
    chunk: &'a [u8],
    columns: &[Column],
    contract: &Contract,
    missing: &mut Vec<usize>,
) -> Result<Vec<Value<'a>>, (Code, u16)> {
    if columns.len() != contract.fields.len() {
        return Err((Code::ColumnCountMismatch, 0));
    }
    let mut values = Vec::with_capacity(columns.len());
    for (position, (field, column)) in contract.fields.iter().zip(columns).enumerate() {
        let refused = |code| (code, (position + 1) as u16);
        let Some(raw) = cell(chunk, *column) else {
            if !field.nullable {
                let code = if *column == Column::Missing {
                    Code::FieldMissing
                } else {
                    Code::NullNotAllowed
                };
                return Err(refused(code));
            }
            if *column == Column::Missing {
                missing.push(position);
            }
            values.push(Value::Null);
            continue;
        };
        let value = match field.kind {
            Kind::Text => std::str::from_utf8(raw)
                .map(|_| Value::Text(raw))
                .map_err(|_| Code::TextNotUtf8),
            Kind::Integer => integer(raw).map(Value::Integer),
            Kind::Date => date(raw).map(Value::Date),
            Kind::Amount => {
                let currency = field.currency.and_then(|at| cell(chunk, columns[at]));
                amount(raw, field.scale, currency)
                    .map(|(unscaled, scale)| Value::Amount(unscaled, scale))
            }
        };
        values.push(value.map_err(refused)?);
    }
    Ok(values)
}

/// The rows and rejects of a chunk's records.
pub fn decode(chunk: &[u8], records: &[Record], contract: &Contract) -> (Rows, Vec<Reject>) {
    let mut rows = Rows::new(contract);
    let mut rejects = Vec::new();
    for (index, record) in records.iter().enumerate() {
        let index = index as u32;
        let Some(columns) = &record.columns else {
            rejects.push(Reject {
                index,
                code: Code::FrameMalformed,
                field: 0,
            });
            continue;
        };
        let mut missing = Vec::new();
        let values = match row(chunk, columns, contract, &mut missing) {
            Ok(values) => values,
            Err((code, field)) => {
                rejects.push(Reject { index, code, field });
                continue;
            }
        };
        let mut arrays = rows.arrays.iter_mut();
        for (field, value) in contract.fields.iter().zip(values) {
            let array = arrays.next();
            match (array, value) {
                (Some(Array::Utf8(a)), Value::Text(text)) => a.push(Some(text)),
                (Some(Array::Int64(a)), Value::Integer(number)) => a.push(Some(number)),
                (Some(Array::Date32(a)), Value::Date(days)) => a.push(Some(days)),
                (Some(Array::Decimal(a)), Value::Amount(unscaled, scale)) => {
                    a.push(Some(unscaled));
                    if let Some(Array::Int8(s)) = arrays.next() {
                        // A scale is 0 to 38 (contract and `amount`), so it fits an i8.
                        s.push(i8::try_from(scale).ok());
                    }
                }
                (Some(array), Value::Null) => {
                    array.push_null();
                    if field.kind == Kind::Amount
                        && let Some(scale) = arrays.next()
                    {
                        scale.push_null();
                    }
                }
                _ => unreachable!("the rows follow the contract's own schema"),
            }
        }
        let span = &record.span;
        if let (Some(Array::Int64(offset)), Some(Array::Int64(length))) =
            (arrays.next(), arrays.next())
        {
            offset.push(Some(crate::arrow::wide(span.offset)));
            length.push(Some(crate::arrow::wide(span.length)));
        }
        if let Some(Array::Binary(key)) = arrays.next() {
            key.push(Some(&span.key));
        }
        if let Some(Array::ListUtf8(list)) = arrays.next() {
            list.push(
                missing
                    .iter()
                    .map(|at| contract.fields[*at].name.as_bytes()),
            );
        }
    }
    (rows, rejects)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn integers_follow_python_int() {
        assert_eq!(integer(b"-0"), Ok(0));
        assert_eq!(integer(b"0009"), Ok(9));
        assert_eq!(integer(b"-9223372036854775808"), Ok(i64::MIN));
        assert_eq!(integer(b"9223372036854775808"), Err(Code::ValueUnparseable));
        assert_eq!(integer(b"+1"), Err(Code::ValueUnparseable));
        assert_eq!(integer(b"-"), Err(Code::ValueUnparseable));
        assert_eq!(integer(b""), Err(Code::ValueUnparseable));
    }

    #[test]
    fn dates_follow_fromisoformat() {
        assert_eq!(date(b"1970-01-01"), Ok(0));
        assert_eq!(date(b"2000-02-29"), Ok(11_016));
        assert_eq!(date(b"1900-02-29"), Err(Code::ValueUnparseable));
        assert_eq!(date(b"0000-01-01"), Err(Code::ValueUnparseable));
        assert_eq!(date(b"0001-01-01"), Ok(-719_162));
        assert_eq!(date(b"9999-12-31"), Ok(2_932_896));
    }

    #[test]
    fn amounts_follow_from_text() {
        let usd = Some(&b"USD"[..]);
        assert_eq!(amount(b"1.10", None, usd), Ok((110, 2)));
        assert_eq!(amount(b"-0.5", Some(3), usd), Ok((-500, 3)));
        assert_eq!(
            amount(b"1.000", Some(2), usd),
            Err(Code::AmountUnrepresentable)
        );
        assert_eq!(
            amount(b"1", None, Some(b"usd")),
            Err(Code::CurrencyMalformed)
        );
        assert_eq!(
            amount(b"x", None, Some(b"usd")),
            Err(Code::AmountUnrepresentable)
        );
        assert_eq!(amount(b"1", None, None), Err(Code::CurrencyMalformed));
        let widest = b"99999999999999999999999999999999999999";
        assert!(amount(widest, None, usd).is_ok());
        assert_eq!(
            amount(b"100000000000000000000000000000000000000", None, usd),
            Err(Code::AmountUnrepresentable)
        );
    }
}
