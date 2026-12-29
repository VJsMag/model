//! Dependency-free native experiment: bounded UTF-8 input validation.
#![forbid(unsafe_code)]

#[derive(Debug, PartialEq, Eq)]
pub enum InputError {
    TooLarge,
    InvalidUtf8,
}

pub fn bounded_text(input: &[u8], max_bytes: usize) -> Result<&str, InputError> {
    if input.len() > max_bytes {
        return Err(InputError::TooLarge);
    }
    std::str::from_utf8(input).map_err(|_| InputError::InvalidUtf8)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_invalid_and_oversized_input() {
        assert_eq!(bounded_text(b"abc", 2), Err(InputError::TooLarge));
        assert_eq!(bounded_text(&[255], 1), Err(InputError::InvalidUtf8));
        assert_eq!(bounded_text("Sónar".as_bytes(), 6), Ok("Sónar"));
    }
}
