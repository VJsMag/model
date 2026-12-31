//! A process boundary for the optional native text validator.

use std::io::{self, Read};
use std::process::ExitCode;
use vjsmag_native::{bounded_text, InputError};

const MAX_BYTES: usize = 1_048_576;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args == ["--self-test"] {
        return if bounded_text("Sónar".as_bytes(), 6).is_ok()
            && bounded_text(&[255], 1) == Err(InputError::InvalidUtf8)
            && bounded_text(b"ab", 1) == Err(InputError::TooLarge)
        {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(2)
        };
    }

    let [flag, maximum] = args.as_slice() else {
        return ExitCode::from(2);
    };
    let Ok(maximum) = maximum.parse::<usize>() else {
        return ExitCode::from(2);
    };
    if flag != "--check-utf8" || maximum > MAX_BYTES {
        return ExitCode::from(2);
    }

    let mut buffer = Vec::new();
    if io::stdin()
        .take((maximum + 1) as u64)
        .read_to_end(&mut buffer)
        .is_err()
    {
        return ExitCode::from(2);
    }
    match bounded_text(&buffer, maximum) {
        Ok(_) => ExitCode::SUCCESS,
        Err(InputError::TooLarge) => ExitCode::from(3),
        Err(InputError::InvalidUtf8) => ExitCode::from(4),
    }
}
