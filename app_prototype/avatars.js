/* Плоские векторные аватарки без реальных лиц и ФИО.
   6 мужских и 6 женских вариантов: причёска, очки, борода, одежда.
   Avatars.render(gender, variant, size) -> строка SVG */
(function () {
  'use strict';

  var SKIN = ['#F1D2BB', '#E7BD9E', '#D8A688', '#C78F6F', '#EBC6AA', '#DDB091'];
  var SKIN_SHADE = ['#E2BDA4', '#D6A887', '#C69273', '#B37B5C', '#DAB194', '#CC9C7D'];
  var BG = ['#E6ECF3', '#E8EFEA', '#F1ECE5', '#ECE9F1', '#EFEDE7', '#E6EDF0'];

  // Мужские варианты
  var MALE = [
    { hair: 'crop',   hairColor: '#2F2A27', skin: 0, cloth: '#4F6F95', collar: 'shirt',  glasses: false, beard: false, bg: 0 },
    { hair: 'side',   hairColor: '#5B3F2C', skin: 1, cloth: '#6C8A78', collar: 'tee',    glasses: true,  beard: false, bg: 1 },
    { hair: 'curly',  hairColor: '#2C2622', skin: 3, cloth: '#8A7A9E', collar: 'tee',    glasses: false, beard: false, bg: 3 },
    { hair: 'buzz',   hairColor: '#3A3634', skin: 2, cloth: '#55606E', collar: 'hoodie', glasses: false, beard: true,  bg: 5 },
    { hair: 'quiff',  hairColor: '#8A5D3D', skin: 4, cloth: '#A9785F', collar: 'shirt',  glasses: true,  beard: false, bg: 2 },
    { hair: 'side',   hairColor: '#C29A62', skin: 0, cloth: '#5F7F8C', collar: 'tee',    glasses: false, beard: true,  bg: 4 }
  ];

  // Женские варианты
  var FEMALE = [
    { hair: 'bob',      hairColor: '#3B2C25', skin: 0, cloth: '#5C7EA3', collar: 'round', glasses: false, bg: 0 },
    { hair: 'long',     hairColor: '#6B4A33', skin: 4, cloth: '#7D927F', collar: 'vneck', glasses: false, bg: 1 },
    { hair: 'ponytail', hairColor: '#2E2826', skin: 2, cloth: '#9A7F98', collar: 'round', glasses: true,  bg: 3 },
    { hair: 'bun',      hairColor: '#A8774F', skin: 1, cloth: '#B07F66', collar: 'vneck', glasses: false, bg: 2 },
    { hair: 'curlyLong',hairColor: '#4A3226', skin: 3, cloth: '#5E6C7C', collar: 'round', glasses: false, bg: 5 },
    { hair: 'pixie',    hairColor: '#C9A26B', skin: 5, cloth: '#6F8E96', collar: 'vneck', glasses: true,  bg: 4 }
  ];

  function backHair(v) {
    var c = v.hairColor;
    switch (v.hair) {
      case 'bob':
        return '<path d="M18 30C17 17 24 12.5 32 12.5S47 17 46 30L46.6 40.5C43.5 42.4 40.6 42.4 38.8 41.2H25.2C23.4 42.4 20.5 42.4 17.4 40.5Z" fill="' + c + '"/>';
      case 'long':
        return '<path d="M17.6 30C16.6 17 24 12 32 12S47.4 17 46.4 30L48 58H16Z" fill="' + c + '"/>';
      case 'ponytail':
        return '<path d="M40.5 18.5C48.5 18 51 30 47.6 41C46.2 45.4 43 45.6 42.6 41.2C44.2 33 43.2 25 40 20.6Z" fill="' + c + '"/>';
      case 'bun':
        return '<circle cx="32" cy="11.6" r="5.4" fill="' + c + '"/>';
      case 'curlyLong':
        return '<g fill="' + c + '">' +
          '<circle cx="20" cy="22" r="6"/><circle cx="44" cy="22" r="6"/>' +
          '<circle cx="18.6" cy="31" r="5.6"/><circle cx="45.4" cy="31" r="5.6"/>' +
          '<circle cx="19.4" cy="40" r="5.2"/><circle cx="44.6" cy="40" r="5.2"/>' +
          '<circle cx="21.6" cy="47.6" r="4.4"/><circle cx="42.4" cy="47.6" r="4.4"/>' +
          '<circle cx="32" cy="15" r="8"/></g>';
      default:
        return '';
    }
  }

  function frontHair(v) {
    var c = v.hairColor;
    switch (v.hair) {
      case 'crop':
        return '<path d="M20.6 28C19.8 19 25 14.5 32 14.5S44.2 19 43.4 28C42.6 24 41 22 38.5 21.2C34 22.6 28 22.4 24.5 21C22.6 22.4 21.2 24.6 20.6 28Z" fill="' + c + '"/>';
      case 'side':
        return '<path d="M20.6 28C19.5 18.5 25 14 32.5 14S44.5 19 43.4 27.5C42.5 23 40.5 21 37 20.4C33 20 27 23.5 22.5 23.8C21.5 25 21 26.4 20.6 28Z" fill="' + c + '"/>';
      case 'curly':
        return '<g fill="' + c + '">' +
          '<path d="M20.8 28C20.2 20 25 16 32 16S43.8 20 43.2 28C41 23.5 37 22 32 22S23 23.5 20.8 28Z"/>' +
          '<circle cx="22.4" cy="21.6" r="3.8"/><circle cx="26" cy="17.4" r="4"/><circle cx="31" cy="15.2" r="4.2"/>' +
          '<circle cx="36" cy="15.6" r="4.1"/><circle cx="40.4" cy="18.6" r="4"/><circle cx="42.6" cy="23" r="3.2"/>' +
          '<circle cx="21.2" cy="25.4" r="2.6"/></g>';
      case 'buzz':
        return '<path d="M21 26.4C20.5 18 25.5 15.2 32 15.2S43.5 18 43 26.4C41 21.6 37 19.8 32 19.8S23 21.6 21 26.4Z" fill="' + c + '" opacity=".9"/>';
      case 'quiff':
        return '<path d="M20.8 27C20 18 24 12.8 31 12.2C36 11.8 41.5 13 43 18C44 21 43.6 24.5 43.2 27C42 23 40 21.2 37 21C33 20.8 30 19.5 28.5 18.8C26 21 23 22.5 20.8 27Z" fill="' + c + '"/>';
      case 'bob':
        return '<path d="M20.8 27C21 18 26 15 32 15S43 18 43.2 27C40 21.8 35 20.6 30 21C26 21.4 23 23 20.8 27Z" fill="' + c + '"/>';
      case 'long':
        return '<path d="M20.8 30C20 19 25 15 32 15S44 19 43.2 30C42.5 24 40 21 33 19.5C32.5 21 28 23.5 22.5 25C21.6 26.6 21 28 20.8 30Z" fill="' + c + '"/>';
      case 'ponytail':
      case 'bun':
        return '<path d="M20.8 28C20.5 18 25.5 14.5 32 14.5S43.5 18 43.2 28C42 23 38 20.5 32 20.5S22 23 20.8 28Z" fill="' + c + '"/>' +
          (v.hair === 'ponytail' ? '<rect x="40.2" y="18.4" width="3.2" height="3.2" rx="1.2" fill="#5D6878"/>' : '');
      case 'curlyLong':
        return '<path d="M20.8 28C20.6 19 25.5 15 32 15S43.4 19 43.2 28C41 22.6 37 21 32 21.4S23 23 20.8 28Z" fill="' + c + '"/>';
      case 'pixie':
        return '<path d="M20.6 28C20 18 25 14 32 14S44 18.5 43.4 27C42 22.5 39 20.5 35.5 20.5C31 21.5 26 24 21.8 24.5C21 25.6 20.8 26.8 20.6 28Z" fill="' + c + '"/>';
      default:
        return '';
    }
  }

  function clothes(v, female) {
    var c = v.cloth;
    var body = '<path d="M9 66C9 52 19 45.5 32 45.5S55 52 55 66Z" fill="' + c + '"/>';
    var detail = '';
    switch (v.collar) {
      case 'shirt':
        detail = '<path d="M26.6 45.8L32 52L37.4 45.8L35.2 44.6L32 48L28.8 44.6Z" fill="#F4F6F8"/>';
        break;
      case 'hoodie':
        detail = '<path d="M24.5 46.4C26 51 29 52.8 32 52.8S38 51 39.5 46.4" fill="none" stroke="rgba(0,0,0,.18)" stroke-width="1.4"/>' +
          '<path d="M29.6 52.4V57M34.4 52.4V57" stroke="rgba(255,255,255,.55)" stroke-width="1.1" stroke-linecap="round"/>';
        break;
      case 'vneck':
        detail = '<path d="M28 45.8L32 51L36 45.8" fill="none" stroke="rgba(0,0,0,.14)" stroke-width="1.2"/>';
        break;
      case 'round':
        detail = '<path d="M27.2 46C28.6 48.2 30.2 49 32 49S35.4 48.2 36.8 46" fill="none" stroke="rgba(0,0,0,.14)" stroke-width="1.2"/>';
        break;
      default:
        detail = '<path d="M27.4 46C28.8 47.8 30.3 48.6 32 48.6S35.2 47.8 36.6 46" fill="none" stroke="rgba(0,0,0,.12)" stroke-width="1.2"/>';
    }
    return body + detail;
  }

  function face(v, female) {
    var skin = SKIN[v.skin];
    var shade = SKIN_SHADE[v.skin];
    var out = '';
    out += '<rect x="27" y="36" width="10" height="11" rx="4" fill="' + shade + '"/>';
    out += '<circle cx="21" cy="29.6" r="2.4" fill="' + shade + '"/><circle cx="43" cy="29.6" r="2.4" fill="' + shade + '"/>';
    out += '<ellipse cx="32" cy="29" rx="11" ry="12.6" fill="' + skin + '"/>';
    if (v.beard) {
      out += '<path d="M21.4 29.5C21.8 38 26 42.2 32 42.2S42.2 38 42.6 29.5C41.2 33.8 39 36.4 36 36.9C34 35.7 30 35.7 28 36.9C25 36.4 22.8 33.8 21.4 29.5Z" fill="' + v.hairColor + '" opacity=".92"/>';
    }
    // брови
    out += '<path d="M25.6 25.4Q27.6 24.3 29.6 25.2M34.4 25.2Q36.4 24.3 38.4 25.4" fill="none" stroke="' + v.hairColor + '" stroke-width="1.2" stroke-linecap="round"/>';
    // глаза
    out += '<circle cx="27.6" cy="29.2" r="1.35" fill="#2A2A2E"/><circle cx="36.4" cy="29.2" r="1.35" fill="#2A2A2E"/>';
    if (female) {
      out += '<path d="M25.9 28.2L25.1 27.6M38.1 28.2L38.9 27.6" stroke="#2A2A2E" stroke-width=".8" stroke-linecap="round"/>';
    }
    // нос и рот
    out += '<path d="M32 30.6V32.6" stroke="' + shade + '" stroke-width="1.1" stroke-linecap="round"/>';
    out += '<path d="M29.2 35Q32 37 34.8 35" fill="none" stroke="' + (female ? '#B0605A' : (v.beard ? '#E9D8CC' : '#9A5B4B')) + '" stroke-width="1.2" stroke-linecap="round"/>';
    if (v.glasses) {
      out += '<g fill="none" stroke="#33363C" stroke-width="1.1">' +
        '<rect x="23.6" y="26.4" width="8" height="5.8" rx="2.4"/><rect x="32.4" y="26.4" width="8" height="5.8" rx="2.4"/>' +
        '<path d="M31.6 28.6H32.4M23.6 28.4L21.4 27.8M40.4 28.4L42.6 27.8"/></g>';
    }
    return out;
  }

  var uid = 0;

  function render(gender, variant, size) {
    var female = gender === 'f';
    var list = female ? FEMALE : MALE;
    var v = list[((variant % list.length) + list.length) % list.length];
    var s = size || 40;
    var id = 'av' + (++uid);
    return '<svg class="avatar" width="' + s + '" height="' + s + '" viewBox="0 0 64 64" aria-hidden="true" focusable="false">' +
      '<defs><clipPath id="' + id + '"><circle cx="32" cy="32" r="32"/></clipPath></defs>' +
      '<g clip-path="url(#' + id + ')">' +
      '<rect width="64" height="64" fill="' + BG[v.bg] + '"/>' +
      '<g transform="translate(32 40) scale(1.15) translate(-32 -40)">' +
      backHair(v) +
      clothes(v, female) +
      face(v, female) +
      frontHair(v) +
      '</g></g></svg>';
  }

  window.Avatars = {
    render: render,
    count: { m: MALE.length, f: FEMALE.length }
  };
})();
