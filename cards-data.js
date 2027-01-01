/* ═══ THE CARDS ═══════════════════════════════════════════════════════════
   One list feeds both the page (cards.html) and the stories (story.html).

   A card goes live only when BOTH `link` and `checked` are filled. Until then
   its button is disabled and everything carries a SAMPLE stamp.

   link     the personal referral link from the bank
   checked  the date the bonus, spend, fee AND the bank's sharing rules were
            last read on the bank's own page, e.g. "4 January 2027"
   face     two colours for the drawn card. Generic on purpose: bank card art
            and logos are the bank's property.

   flight   The three below are real SavvyAviator bookings from the ledger in
            README.md. Pair a card only with a flight its points can reach, and
            check the points price still holds. For a flight nobody has booked
            yet, set booked:false, and the price is labelled an estimate.
   ═════════════════════════════════════════════════════════════════════════ */
window.SAV_CARDS = [
  { name:"Card name one", issuer:"Bank", face:["#14201A","#33493D"],
    bonus:"00,000", unit:"points", spend:"Spend $0,000 in 0 months", fee:"$000 annual fee",
    link:"", checked:"",
    flight:{ cabin:"Business class", from:"GVA", to:"JFK", city:"New York", origin:"Geneva",
             carrier:"Swiss", cash:"$6,244", points:"60,000", program:"Aeroplan", taxes:"$5", booked:true } },
  { name:"Card name two", issuer:"Bank", face:["#1D3A5F","#4E7FA8"],
    bonus:"00,000", unit:"points", spend:"Spend $0,000 in 0 months", fee:"$000 annual fee",
    link:"", checked:"",
    flight:{ cabin:"Business class", from:"DOH", to:"SFO", city:"San Francisco", origin:"Doha",
             carrier:"Qatar Airways", cash:"$4,113", points:"53,846", program:"Qatar Avios", taxes:"$93", booked:true } },
  { name:"Card name three", issuer:"Bank", face:["#7A5A1E","#C49A4A"],
    bonus:"00,000", unit:"miles", spend:"Spend $0,000 in 0 months", fee:"$000 annual fee",
    link:"", checked:"",
    flight:{ cabin:"Business class", from:"HND", to:"SFO", city:"San Francisco", origin:"Tokyo",
             carrier:"Japan Airlines", cash:"$4,800", points:"60,000", program:"AAdvantage", taxes:"$45", booked:true } }
];
window.SAV_READY = function(c){ return !!(c.link && c.checked); };
