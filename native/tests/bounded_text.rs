use vjsmag_native::{bounded_text, InputError};

#[test]
fn matches_python_boundary_vectors() {
    for line in include_str!("fixtures/bounded-text.tsv").lines() {
        let mut fields = line.split('\t');
        let limit = fields.next().unwrap().parse().unwrap();
        let hex = fields.next().unwrap();
        let expected = fields.next().unwrap();
        assert!(fields.next().is_none());
        let bytes: Vec<u8> = (0..hex.len())
            .step_by(2)
            .map(|index| u8::from_str_radix(&hex[index..index + 2], 16).unwrap())
            .collect();
        let status = match bounded_text(&bytes, limit) {
            Ok(text) => {
                assert_eq!(text.as_bytes(), bytes);
                "ok"
            }
            Err(InputError::TooLarge) => "record_size",
            Err(InputError::InvalidUtf8) => "invalid_utf8",
        };
        assert_eq!(status, expected, "{line}");
    }
}
