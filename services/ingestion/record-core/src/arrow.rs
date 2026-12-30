//! The rows as an Arrow IPC stream, byte for byte as pyarrow writes them (`protocol.py`):
//! the schema message, one uncompressed record batch, then the end-of-stream marker.
//!
//! The flatbuffers are built in Arrow C++'s order (`ipc/metadata_internal.cc`), and each table
//! adds its fields in the order `flatc` generates for C++, skipping a field at its default.

use flatbuffers::{FlatBufferBuilder, WIPOffset};

use crate::contract::{Contract, Kind, SCALE_SUFFIX};

const CONTINUATION: [u8; 4] = [0xff; 4];
const ALIGNMENT: usize = 8;
const METADATA_V5: i16 = 4;
const HEADER_SCHEMA: u8 = 1;
const HEADER_RECORD_BATCH: u8 = 3;
const TYPE_INT: u8 = 2;
const TYPE_BINARY: u8 = 4;
const TYPE_UTF8: u8 = 5;
const TYPE_DECIMAL: u8 = 7;
const TYPE_DATE: u8 = 8;
const TYPE_LIST: u8 = 12;
const DATE_UNIT_DAY: i16 = 0;
const DATE_UNIT_DEFAULT: i16 = 1;

const fn slot(id: u16) -> u16 {
    4 + 2 * id
}

/// A validity bitmap: one bit per value, least significant first.
#[derive(Default)]
pub struct Validity {
    bits: Vec<u8>,
    len: usize,
    nulls: usize,
}

impl Validity {
    fn push(&mut self, valid: bool) {
        if self.len.is_multiple_of(8) {
            self.bits.push(0);
        }
        if valid {
            let last = self.bits.len() - 1;
            self.bits[last] |= 1 << (self.len % 8);
        } else {
            self.nulls += 1;
        }
        self.len += 1;
    }
}

/// Fixed-width values; a null holds zeros, as Arrow C++ builders write it.
#[derive(Default)]
pub struct Fixed<const WIDTH: usize> {
    validity: Validity,
    data: Vec<u8>,
}

impl<const WIDTH: usize> Fixed<WIDTH> {
    fn push_bytes(&mut self, bytes: Option<[u8; WIDTH]>) {
        self.validity.push(bytes.is_some());
        self.data.extend_from_slice(&bytes.unwrap_or([0; WIDTH]));
    }
}

pub type Int64 = Fixed<8>;
pub type Date32 = Fixed<4>;
pub type Decimal = Fixed<16>;
pub type Int8 = Fixed<1>;

impl Int64 {
    pub fn push(&mut self, value: Option<i64>) {
        self.push_bytes(value.map(i64::to_le_bytes));
    }
}

impl Date32 {
    pub fn push(&mut self, value: Option<i32>) {
        self.push_bytes(value.map(i32::to_le_bytes));
    }
}

impl Decimal {
    pub fn push(&mut self, value: Option<i128>) {
        self.push_bytes(value.map(i128::to_le_bytes));
    }
}

impl Int8 {
    pub fn push(&mut self, value: Option<i8>) {
        self.push_bytes(value.map(i8::to_le_bytes));
    }
}

/// Variable-width values (utf8, binary): 32-bit offsets and the bytes.
pub struct Var {
    validity: Validity,
    offsets: Vec<u8>,
    data: Vec<u8>,
}

impl Default for Var {
    fn default() -> Self {
        Self {
            validity: Validity::default(),
            offsets: 0i32.to_le_bytes().to_vec(),
            data: Vec::new(),
        }
    }
}

impl Var {
    pub fn push(&mut self, value: Option<&[u8]>) {
        self.validity.push(value.is_some());
        self.data.extend_from_slice(value.unwrap_or_default());
        let end = i32::try_from(self.data.len()).unwrap_or(i32::MAX);
        self.offsets.extend_from_slice(&end.to_le_bytes());
    }
}

/// `list<item: string>`, never null.
#[derive(Default)]
pub struct ListUtf8 {
    validity: Validity,
    offsets: Vec<u8>,
    child: Var,
    items: i32,
}

impl ListUtf8 {
    pub fn push<'a>(&mut self, items: impl Iterator<Item = &'a [u8]>) {
        if self.offsets.is_empty() {
            self.offsets.extend_from_slice(&0i32.to_le_bytes());
        }
        self.validity.push(true);
        for item in items {
            self.child.push(Some(item));
            self.items += 1;
        }
        self.offsets.extend_from_slice(&self.items.to_le_bytes());
    }
}

pub enum Array {
    Utf8(Var),
    Binary(Var),
    Int64(Int64),
    Date32(Date32),
    Decimal(Decimal),
    Int8(Int8),
    ListUtf8(ListUtf8),
}

impl Array {
    pub fn push_null(&mut self) {
        match self {
            Array::Utf8(a) | Array::Binary(a) => a.push(None),
            Array::Int64(a) => a.push(None),
            Array::Date32(a) => a.push(None),
            Array::Decimal(a) => a.push(None),
            Array::Int8(a) => a.push(None),
            Array::ListUtf8(_) => unreachable!("_lp_missing is never null"),
        }
    }
}

/// The columns of `reference.arrow_schema(contract)`, in its order.
pub struct Rows {
    pub names: Vec<String>,
    pub arrays: Vec<Array>,
}

impl Rows {
    pub fn new(contract: &Contract) -> Self {
        let mut names = Vec::new();
        let mut arrays = Vec::new();
        for field in &contract.fields {
            names.push(field.name.clone());
            match field.kind {
                Kind::Text => arrays.push(Array::Utf8(Var::default())),
                Kind::Integer => arrays.push(Array::Int64(Int64::default())),
                Kind::Date => arrays.push(Array::Date32(Date32::default())),
                Kind::Amount => {
                    arrays.push(Array::Decimal(Decimal::default()));
                    names.push(field.name.clone() + SCALE_SUFFIX);
                    arrays.push(Array::Int8(Int8::default()));
                }
            }
        }
        for name in ["_lp_offset", "_lp_length"] {
            names.push(name.to_owned());
            arrays.push(Array::Int64(Int64::default()));
        }
        names.push("_lp_native_key".to_owned());
        arrays.push(Array::Binary(Var::default()));
        names.push("_lp_missing".to_owned());
        arrays.push(Array::ListUtf8(ListUtf8::default()));
        Self { names, arrays }
    }

    fn rows(&self) -> usize {
        match self.arrays.last() {
            Some(Array::ListUtf8(list)) => list.validity.len,
            _ => 0,
        }
    }
}

type Field = WIPOffset<flatbuffers::TableFinishedWIPOffset>;

fn table(fbb: &mut FlatBufferBuilder, add: impl FnOnce(&mut FlatBufferBuilder)) -> Field {
    let start = fbb.start_table();
    add(fbb);
    fbb.end_table(start)
}

/// Arrow C++ visits the type (children first) before it writes the name. `CreateField` then adds
/// `custom_metadata`, children, dictionary, type, name, `type_type`, nullable.
fn field(fbb: &mut FlatBufferBuilder, name: &str, array: &Array) -> Field {
    let mut children: Vec<Field> = Vec::new();
    let (type_type, type_table) = match array {
        Array::Utf8(_) => (TYPE_UTF8, table(fbb, |_| {})),
        Array::Binary(_) => (TYPE_BINARY, table(fbb, |_| {})),
        Array::Int64(_) => (TYPE_INT, int(fbb, 64)),
        Array::Int8(_) => (TYPE_INT, int(fbb, 8)),
        Array::Date32(_) => (
            TYPE_DATE,
            table(fbb, |b| {
                b.push_slot::<i16>(slot(0), DATE_UNIT_DAY, DATE_UNIT_DEFAULT);
            }),
        ),
        Array::Decimal(_) => (
            TYPE_DECIMAL,
            table(fbb, |b| {
                b.push_slot::<i32>(slot(2), 128, 128);
                b.push_slot::<i32>(slot(1), 0, 0);
                b.push_slot::<i32>(slot(0), 38, 0);
            }),
        ),
        Array::ListUtf8(_) => {
            children.push(field(fbb, "item", &Array::Utf8(Var::default())));
            (TYPE_LIST, table(fbb, |_| {}))
        }
    };
    let name = fbb.create_string(name);
    let children = fbb.create_vector(&children);
    table(fbb, |b| {
        b.push_slot_always(slot(5), children);
        b.push_slot_always(slot(3), type_table);
        b.push_slot_always(slot(0), name);
        b.push_slot::<u8>(slot(2), type_type, 0);
        b.push_slot::<bool>(slot(1), true, false);
    })
}

/// `CreateInt`: `bitWidth`, then `is_signed`.
fn int(fbb: &mut FlatBufferBuilder, bits: i32) -> Field {
    table(fbb, |b| {
        b.push_slot::<i32>(slot(0), bits, 0);
        b.push_slot::<bool>(slot(1), true, false);
    })
}

/// `CreateMessage`: `bodyLength`, `custom_metadata`, header, version, `header_type`.
fn message(mut fbb: FlatBufferBuilder, kind: u8, header: Field, body_length: i64) -> Vec<u8> {
    let root = table(&mut fbb, |b| {
        b.push_slot::<i64>(slot(3), body_length, 0);
        b.push_slot_always(slot(2), header);
        b.push_slot::<i16>(slot(0), METADATA_V5, 0);
        b.push_slot::<u8>(slot(1), kind, 0);
    });
    fbb.finish(root, None);
    fbb.finished_data().to_vec()
}

/// A message as the stream holds it: continuation, padded metadata length, metadata, body.
fn frame(out: &mut Vec<u8>, metadata: &[u8], body: &[u8]) {
    let padded = (metadata.len() + 8).next_multiple_of(ALIGNMENT) - 8;
    out.extend_from_slice(&CONTINUATION);
    out.extend_from_slice(&(padded as u32).to_le_bytes());
    out.extend_from_slice(metadata);
    out.resize(out.len() + padded - metadata.len(), 0);
    out.extend_from_slice(body);
}

fn schema_message(rows: &Rows) -> Vec<u8> {
    let mut fbb = FlatBufferBuilder::new();
    let fields: Vec<Field> = rows
        .names
        .iter()
        .zip(&rows.arrays)
        .map(|(name, array)| field(&mut fbb, name, array))
        .collect();
    let fields = fbb.create_vector(&fields);
    // `CreateSchema`: features, custom_metadata, fields, then endianness (Little, the default).
    let schema = table(&mut fbb, |b| b.push_slot_always(slot(1), fields));
    message(fbb, HEADER_SCHEMA, schema, 0)
}

struct Body {
    nodes: Vec<(i64, i64)>,
    buffers: Vec<(i64, i64)>,
    bytes: Vec<u8>,
}

impl Body {
    fn buffer(&mut self, data: &[u8]) {
        self.buffers
            .push((wide(self.bytes.len()), wide(data.len())));
        self.bytes.extend_from_slice(data);
        self.bytes
            .resize(self.bytes.len().next_multiple_of(ALIGNMENT), 0);
    }

    fn validity(&mut self, validity: &Validity) {
        self.nodes.push((wide(validity.len), wide(validity.nulls)));
        if validity.nulls > 0 {
            self.buffer(&validity.bits);
        } else {
            self.buffer(&[]);
        }
    }

    fn var(&mut self, var: &Var) {
        self.validity(&var.validity);
        self.buffer(&var.offsets);
        self.buffer(&var.data);
    }

    fn array(&mut self, array: &Array) {
        match array {
            Array::Utf8(a) | Array::Binary(a) => self.var(a),
            Array::Int64(a) => self.fixed(&a.validity, &a.data),
            Array::Date32(a) => self.fixed(&a.validity, &a.data),
            Array::Decimal(a) => self.fixed(&a.validity, &a.data),
            Array::Int8(a) => self.fixed(&a.validity, &a.data),
            Array::ListUtf8(list) => {
                self.validity(&list.validity);
                if list.offsets.is_empty() {
                    self.buffer(&0i32.to_le_bytes());
                } else {
                    self.buffer(&list.offsets);
                }
                self.var(&list.child);
            }
        }
    }

    fn fixed(&mut self, validity: &Validity, data: &[u8]) {
        self.validity(validity);
        self.buffer(data);
    }
}

/// A vector of 16-byte structs (`FieldNode`, `Buffer`): two i64 each, aligned to 8.
fn structs<'a>(
    fbb: &mut FlatBufferBuilder<'a>,
    items: &[(i64, i64)],
) -> WIPOffset<flatbuffers::Vector<'a, i64>> {
    fbb.start_vector::<i64>(items.len() * 2);
    for (first, second) in items.iter().rev() {
        fbb.push(*second);
        fbb.push(*first);
    }
    fbb.end_vector::<i64>(items.len())
}

fn batch_message(rows: &Rows) -> (Vec<u8>, Vec<u8>) {
    let mut body = Body {
        nodes: Vec::new(),
        buffers: Vec::new(),
        bytes: Vec::new(),
    };
    for array in &rows.arrays {
        body.array(array);
    }
    let mut fbb = FlatBufferBuilder::new();
    let nodes = structs(&mut fbb, &body.nodes);
    let buffers = structs(&mut fbb, &body.buffers);
    // `CreateRecordBatch`: length, then variadicBufferCounts, compression, buffers, nodes.
    let batch = table(&mut fbb, |b| {
        b.push_slot::<i64>(slot(0), wide(rows.rows()), 0);
        b.push_slot_always(slot(2), buffers);
        b.push_slot_always(slot(1), nodes);
    });
    let length = wide(body.bytes.len());
    (message(fbb, HEADER_RECORD_BATCH, batch, length), body.bytes)
}

/// The whole rows message: schema, the one batch, end of stream.
pub fn ipc_stream(rows: &Rows) -> Vec<u8> {
    let mut out = Vec::new();
    frame(&mut out, &schema_message(rows), &[]);
    let (metadata, body) = batch_message(rows);
    frame(&mut out, &metadata, &body);
    out.extend_from_slice(&CONTINUATION);
    out.extend_from_slice(&[0; 4]);
    out
}

/// A count or a byte offset as Arrow's signed 64-bit; a chunk is at most 64 MiB, so it fits.
pub fn wide(number: usize) -> i64 {
    i64::try_from(number).unwrap_or(i64::MAX)
}
