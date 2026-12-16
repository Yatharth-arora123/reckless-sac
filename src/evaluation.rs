use std::sync::atomic::Ordering;

use crate::{
    lookup::king_attacks,
    thread::ThreadData,
    types::{PieceType, Score},
};

pub fn correct_eval(td: &ThreadData, raw_eval: i32, correction_value: i32) -> i32 {
    let stm = td.board.side_to_move();
    let mut eval = (raw_eval * (21032 + td.board.material())
        + td.optimism[stm] * (1548 + td.board.material()))
        / 27015;

    eval = eval * (200 - td.board.fiftymove_clock() as i32) / 200;

    eval += correction_value;

    let sac_level = td.shared.sacrifice_level.load(Ordering::Acquire).clamp(0, 100);
    if sac_level > 0 {
        let opp_king = td.board.king_square(!stm);
        let our_king = td.board.king_square(stm);

        let opp_zone = king_attacks(opp_king) | opp_king.to_bb();
        let our_zone = king_attacks(our_king) | our_king.to_bb();

        let our_king_attackers =
            (td.board.colors(stm) & !td.board.pieces(PieceType::King) & opp_zone).popcount() as i32;
        let opp_shield = (td.board.colored_pieces(!stm, PieceType::Pawn) & opp_zone).popcount() as i32;
        let our_shield = (td.board.colored_pieces(stm, PieceType::Pawn) & our_zone).popcount() as i32;
        let hanging_ours = (td.board.all_threats() & td.board.colors(stm)).popcount() as i32;

        // Compute material imbalance so sacrificed material is discounted when attacking
        let mat_for = |c| {
            100 * td.board.colored_pieces(c, PieceType::Pawn).popcount() as i32
                + 320 * td.board.colored_pieces(c, PieceType::Knight).popcount() as i32
                + 330 * td.board.colored_pieces(c, PieceType::Bishop).popcount() as i32
                + 500 * td.board.colored_pieces(c, PieceType::Rook).popcount() as i32
                + 900 * td.board.colored_pieces(c, PieceType::Queen).popcount() as i32
        };
        let mat_diff = mat_for(stm) - mat_for(!stm);

        let mut sac_bonus = 55 * our_king_attackers + 28 * (3 - opp_shield).max(0) - 10 * (3 - our_shield).max(0);
        if our_king_attackers > 0 && hanging_ours > 0 {
            sac_bonus += 35 * hanging_ours.min(2);
        }
        if mat_diff < 0 && our_king_attackers > 0 {
            // Discount up to ~2.5 pawns of sacrificed material when actively attacking the king
            sac_bonus += (-mat_diff).min(250) * 40 / 100;
        }
        // Contempt / optimism boost
        sac_bonus += 35;

        eval += sac_bonus * sac_level / 100;
    }

    eval.clamp(-Score::TB_WIN_IN_MAX + 1, Score::TB_WIN_IN_MAX - 1)
}
